"""Offline proof that the governed agent graph repairs, stops, and audits.

No Ollama required: the LLM is stubbed so each scenario is deterministic. The
real langgraph graph, the real sql_validator, and the real audit log all run.
Run: py -3.11 -m pytest tests/test_repair_loop.py -q   (from C:/Projects/OpsMind)
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules import agent_graph, database
from modules.llm import LLMUnavailableError


def _reset_graph():
    agent_graph._GRAPH = None


def _use_temp_audit(monkeypatch):
    d = tempfile.mkdtemp()
    from modules import audit_log
    monkeypatch.setattr(audit_log, "AUDIT_FILE", Path(d) / "audit.jsonl")
    # agent_graph imported the log_* names directly; they close over AUDIT_FILE
    # via log_event, so patching the module global is enough.
    return audit_log.AUDIT_FILE


def _known_tables():
    return ["production", "products", "orders"]


def test_repair_loop_recovers_from_bad_first_sql(monkeypatch):
    """First LLM SQL hits an unknown table; the error feeds back and the second
    attempt is valid and executes. Proves self-correction, bounded at 2."""
    _reset_graph()
    audit_file = _use_temp_audit(monkeypatch)
    calls = {"n": 0}

    def fake_get_response(prompt, system_prompt=None, context=None, format=None, raise_on_error=False):
        calls["n"] += 1
        if calls["n"] == 1:
            return "SELECT * FROM widgets"          # unknown table -> validation fails
        if "rejected" in prompt.lower():
            return "SELECT * FROM production"        # repair uses the error hint
        return "Explanation: 3 rows."                # explain node

    monkeypatch.setattr(agent_graph, "get_response", fake_get_response)
    monkeypatch.setattr(agent_graph, "find_matching_query", lambda q: (None, None))
    monkeypatch.setattr(database, "discover_tables", _known_tables)
    monkeypatch.setattr(database, "discover_columns", lambda t: [])
    monkeypatch.setattr(database, "query", lambda sql: pd.DataFrame({"x": [1, 2, 3]}))

    out = agent_graph.ask("show me production")
    assert out["error"] is False, out
    assert out["attempts"] == 2, f"expected one repair, got {out['attempts']}"
    assert "production" in out["sql"].lower()
    assert out["data"] is not None and len(out["data"]) == 3

    events = [json.loads(l) for l in audit_file.read_text().splitlines()]
    gen = [e for e in events if e["event"] == "sql_generated" and e.get("source") == "llm"]
    assert any(e.get("attempt") == 1 for e in gen) and any(e.get("attempt") == 2 for e in gen)
    assert any(e.get("model_digest") is not None or "model" in e for e in gen)
    assert any(e["event"] == "sql_validated" and e["passed"] is False for e in events)


def test_repair_loop_is_bounded(monkeypatch):
    """Every attempt is invalid; the loop must stop at MAX_ATTEMPTS, not spin."""
    _reset_graph()
    _use_temp_audit(monkeypatch)

    def always_bad(prompt, system_prompt=None, context=None, format=None, raise_on_error=False):
        return "SELECT * FROM ghost_table"

    monkeypatch.setattr(agent_graph, "get_response", always_bad)
    monkeypatch.setattr(agent_graph, "find_matching_query", lambda q: (None, None))
    monkeypatch.setattr(database, "discover_tables", _known_tables)
    monkeypatch.setattr(database, "discover_columns", lambda t: [])
    monkeypatch.setattr(database, "query", lambda sql: pd.DataFrame())

    out = agent_graph.ask("show me ghosts")
    assert out["error"] is True
    assert out["attempts"] == agent_graph.MAX_ATTEMPTS
    assert "unknown table" in out["explanation"].lower()


def test_backend_outage_is_not_retried_or_confused_with_an_answer(monkeypatch):
    """A dead LLM raises LLMUnavailableError: one attempt, distinct error, and
    the outage is never recorded as generated SQL."""
    _reset_graph()
    audit_file = _use_temp_audit(monkeypatch)

    def dead_backend(prompt, system_prompt=None, context=None, format=None, raise_on_error=False):
        if raise_on_error:
            raise LLMUnavailableError("LLM backend unreachable: connection refused")
        return "LLM Error: connection refused"

    monkeypatch.setattr(agent_graph, "get_response", dead_backend)
    monkeypatch.setattr(agent_graph, "find_matching_query", lambda q: (None, None))
    monkeypatch.setattr(database, "discover_tables", _known_tables)
    monkeypatch.setattr(database, "discover_columns", lambda t: [])

    out = agent_graph.ask("anything")
    assert out["error"] is True
    assert out["attempts"] == 1, "a dead backend must not be retried"
    assert "unreachable" in out["explanation"].lower()

    events = [json.loads(l) for l in audit_file.read_text().splitlines()]
    gen = [e for e in events if e["event"] == "sql_generated"]
    assert gen == [], "an outage must never be audited as generated SQL"


def test_library_hit_skips_llm_and_still_validates(monkeypatch):
    """A library match runs vetted SQL through validation without calling the LLM."""
    _reset_graph()
    _use_temp_audit(monkeypatch)
    llm_calls = {"n": 0}

    def counting_llm(prompt, system_prompt=None, context=None, format=None, raise_on_error=False):
        llm_calls["n"] += 1
        return "Explanation." if "Results:" in prompt else "SELECT 1"

    monkeypatch.setattr(agent_graph, "get_response", counting_llm)
    monkeypatch.setattr(agent_graph, "find_matching_query",
                        lambda q: ("SELECT * FROM production", "prod rows"))
    monkeypatch.setattr(database, "discover_tables", _known_tables)
    monkeypatch.setattr(database, "discover_columns", lambda t: [])
    monkeypatch.setattr(database, "query", lambda sql: pd.DataFrame({"x": [1]}))

    out = agent_graph.ask("production summary")
    assert out["error"] is False
    assert out["attempts"] == 0, "library hit should not invoke SQL generation"
    # only the explain node calls the LLM
    assert llm_calls["n"] == 1

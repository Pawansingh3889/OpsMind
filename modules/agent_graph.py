"""LangGraph multi-step agent for structured NL-to-SQL query flow.

This is the one governed path: the Streamlit app and the MCP surface both run a
question through this graph, so schema validation, the repair loop, and the
audit log are on the path users actually hit -- not a parallel shadow.

Nodes:
  1. detect_domain   -- identifies the business domain from the question
  2. check_library   -- pre-built query library fast-path match
  3. generate_sql    -- LLM generates SQL (with the prior error as a hint on retry)
  4. validate_sql    -- schema-aware safety gate via sql_validator
  5. execute_sql     -- runs the validated query
  6. explain_results -- LLM explains results in plain business terms

Repair loop: a validation or execution failure feeds its (model-actionable)
error back into generate_sql, bounded by MAX_ATTEMPTS. An LLM backend outage is
a typed, non-retryable failure -- retrying a dead backend is pointless, and it
must never be confused with a bad answer.
"""

from __future__ import annotations

import logging
import time
from typing import TypedDict

from langgraph.graph import END, StateGraph

from modules import database
from modules.audit_log import (
    log_execution,
    log_question,
    log_sql_generated,
    log_validation,
)
from modules.llm import (
    LLMUnavailableError,
    get_response,
    model_fingerprint,
    prompt_sha,
)
from modules.query_library import find_matching_query
from modules.schema_registry import detect_domain, get_prompt_for_question
from modules.sql_validator import validate_sql

log = logging.getLogger(__name__)

# Max LLM generation attempts (initial + repairs). 2 = one generate + one repair.
MAX_ATTEMPTS = 2

# ---------------------------------------------------------------------------
# State
# ---------------------------------------------------------------------------

class AgentState(TypedDict, total=False):
    question: str
    domain: str
    sql: str
    results: object  # pandas DataFrame or None
    explanation: str
    error: str
    last_error: str      # carried back into generate_sql as a correction hint
    attempts: int        # LLM generations so far
    infra_error: bool    # backend outage -> do not retry


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

EXPLAIN_PROMPT = (
    "Explain these SQL results to a manager in 2-3 sentences. "
    "Use GBP and kg. Flag problems. Be concise."
)

def detect_domain_node(state: AgentState) -> AgentState:
    """Node 1: Detect the business domain from the user question."""
    log_question(state["question"])
    domain = detect_domain(state["question"])
    return {"domain": domain}


def check_library_node(state: AgentState) -> AgentState:
    """Node 2: Check the pre-built query library for a fast-path match."""
    sql, _desc = find_matching_query(state["question"])
    if sql:
        log_sql_generated(sql.strip(), state.get("domain", "unknown"), source="library")
        return {"sql": sql.strip()}
    return {}


def generate_sql_node(state: AgentState) -> AgentState:
    """Node 3: Generate SQL via the LLM.

    On a repair pass the prior error is appended so the model can self-correct
    instead of repeating the mistake. A backend outage raises and is recorded as
    a typed infra error, never as generated SQL.
    """
    attempts = state.get("attempts", 0) + 1
    sql_prompt = get_prompt_for_question(state["question"])

    user_msg = state["question"]
    last_error = state.get("last_error")
    if last_error:
        user_msg = (
            f"{state['question']}\n\n"
            f"Your previous SQL was rejected: {last_error}\n"
            "Return corrected SQL only."
        )

    try:
        sql = get_response(user_msg, system_prompt=sql_prompt, raise_on_error=True)
    except LLMUnavailableError as exc:
        return {
            "error": str(exc),
            "infra_error": True,
            "attempts": attempts,
        }

    # Clean markdown fences the LLM sometimes wraps around SQL
    sql = sql.strip()
    if sql.startswith("```"):
        sql = sql.split("\n", 1)[1] if "\n" in sql else sql[3:]
    if sql.endswith("```"):
        sql = sql[:-3]
    sql = sql.strip()
    if sql.lower().startswith("sql"):
        sql = sql[3:].strip()

    fp = model_fingerprint()
    log_sql_generated(
        sql,
        state.get("domain", "unknown"),
        source="llm",
        model=fp.get("model"),
        model_digest=fp.get("digest"),
        prompt_sha=prompt_sha(sql_prompt, user_msg),
        attempt=attempts,
    )
    # Clear any prior error now that we have a fresh candidate.
    return {"sql": sql, "attempts": attempts, "error": "", "last_error": ""}


def validate_sql_node(state: AgentState) -> AgentState:
    """Node 4: Schema-aware safety gate using sql_validator.

    Checks statement type, injection patterns, table/column existence,
    and enforces a row limit.
    """
    sql = state.get("sql", "")

    try:
        known_tables = database.discover_tables()
    except Exception:
        log.warning("Could not discover tables; skipping schema validation")
        known_tables = None

    result = validate_sql(
        sql,
        known_tables=known_tables,
        column_resolver=database.discover_columns,
    )

    if result.warnings:
        log.warning("SQL validation warnings: %s", result.warnings)

    if not result.is_valid:
        log_validation(passed=False, warnings=result.warnings, error=result.error_message)
        return {"error": result.error_message, "last_error": result.error_message}

    log_validation(passed=True, warnings=result.warnings)
    # Use the (possibly amended) SQL with row-limit enforced
    return {"sql": result.sql}


def execute_sql_node(state: AgentState) -> AgentState:
    """Node 5: Execute the validated SQL query."""
    sql = state.get("sql", "")
    t0 = time.perf_counter()
    try:
        df = database.query(sql)
        duration_ms = (time.perf_counter() - t0) * 1000
        log_execution(sql, row_count=len(df), duration_ms=duration_ms)
        return {"results": df}
    except Exception as exc:
        duration_ms = (time.perf_counter() - t0) * 1000
        log_execution(sql, row_count=0, duration_ms=duration_ms, error=str(exc))
        msg = f"SQL error: {exc}"
        return {"results": None, "error": msg, "last_error": msg}


def explain_results_node(state: AgentState) -> AgentState:
    """Node 6: LLM explains the query results in business terms."""
    df = state.get("results")
    if df is None or (hasattr(df, "empty") and df.empty):
        return {
            "explanation": "No data found. Try adjusting the date range or search terms.",
        }

    data_summary = df.head(20).to_string()
    prompt = (
        f"Question: {state['question']}\n\n"
        f"SQL: {state.get('sql', '')}\n\n"
        f"Results:\n{data_summary}\n\n"
        "Explain:"
    )
    try:
        explanation = get_response(prompt, system_prompt=EXPLAIN_PROMPT, raise_on_error=True)
    except LLMUnavailableError:
        # We have the data; only the narration failed. Return the data with a note.
        explanation = "(Results retrieved; explanation unavailable -- LLM backend is down.)"
    return {"explanation": explanation}


# ---------------------------------------------------------------------------
# Routing helpers
# ---------------------------------------------------------------------------

def _should_retry(state: AgentState) -> bool:
    """Retry generation only for fixable errors, and only within the budget."""
    return not state.get("infra_error") and state.get("attempts", 0) < MAX_ATTEMPTS


def _after_check_library(state: AgentState) -> str:
    """If the library returned SQL, skip LLM generation."""
    if state.get("sql"):
        return "validate_sql"
    return "generate_sql"


def _after_generate_sql(state: AgentState) -> str:
    """A backend outage stops here; otherwise validate the candidate SQL."""
    if state.get("error"):
        return END
    return "validate_sql"


def _after_validate_sql(state: AgentState) -> str:
    """Valid -> execute. Fixable error with budget left -> regenerate. Else stop."""
    if not state.get("error"):
        return "execute_sql"
    return "generate_sql" if _should_retry(state) else END


def _after_execute_sql(state: AgentState) -> str:
    """Execution error with budget left -> regenerate. Else explain (or stop)."""
    if state.get("error"):
        return "generate_sql" if _should_retry(state) else END
    return "explain_results"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_graph():
    """Construct and compile the LangGraph state graph with the repair loop."""
    graph = StateGraph(AgentState)

    graph.add_node("detect_domain", detect_domain_node)
    graph.add_node("check_library", check_library_node)
    graph.add_node("generate_sql", generate_sql_node)
    graph.add_node("validate_sql", validate_sql_node)
    graph.add_node("execute_sql", execute_sql_node)
    graph.add_node("explain_results", explain_results_node)

    graph.set_entry_point("detect_domain")
    graph.add_edge("detect_domain", "check_library")
    graph.add_conditional_edges("check_library", _after_check_library,
                                {"validate_sql": "validate_sql", "generate_sql": "generate_sql"})
    graph.add_conditional_edges("generate_sql", _after_generate_sql,
                                {"validate_sql": "validate_sql", END: END})
    graph.add_conditional_edges("validate_sql", _after_validate_sql,
                                {"execute_sql": "execute_sql", "generate_sql": "generate_sql", END: END})
    graph.add_conditional_edges("execute_sql", _after_execute_sql,
                                {"explain_results": "explain_results", "generate_sql": "generate_sql", END: END})
    graph.add_edge("explain_results", END)

    return graph.compile()


_GRAPH = None


def _graph():
    """Compile once; the graph is stateless so it is safe to reuse."""
    global _GRAPH
    if _GRAPH is None:
        _GRAPH = build_graph()
    return _GRAPH


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def ask(question: str) -> dict:
    """Ask a production question through the governed agent.

    Returns the app-facing shape: sql, data (DataFrame|None), explanation,
    error (bool), plus attempts/domain for observability. On failure the
    explanation carries the error message so the UI always has something to show.
    """
    state = _graph().invoke({"question": question})
    err = state.get("error")
    return {
        "sql": state.get("sql", ""),
        "data": state.get("results"),
        "explanation": state.get("explanation") or err or "No answer produced.",
        "error": bool(err),
        "attempts": state.get("attempts", 0),
        "domain": state.get("domain", "unknown"),
    }

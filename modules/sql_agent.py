"""Natural language to SQL entry point.

This used to be a second, weaker query path: first-word check plus a substring
blocklist, no schema validation, no row cap, no repair, no audit trail. The app
called it directly, so the governed LangGraph agent was never on the live path.

It is now a thin delegator to that agent (``agent_graph.ask``) so there is
exactly one validation path -- schema-aware validation, the repair loop, and
the audit log all run on every question the UI asks. The return shape is
unchanged, so callers (app.py) need no edits.
"""
from modules.agent_graph import ask
from modules.monitoring import capture_exception


def run_query(question):
    """Convert a natural-language question to SQL, execute, and explain.

    Returns {sql, data, explanation, error}. Delegates to the governed agent;
    the pre-built query library, schema validation, the repair loop, and audit
    logging all live inside that graph.
    """
    try:
        return ask(question)
    except Exception as e:
        capture_exception(e)
        return {
            "sql": "",
            "data": None,
            "explanation": f"Query failed: {e}",
            "error": True,
        }

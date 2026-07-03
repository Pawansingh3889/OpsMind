"""Ollama LLM connection for OpsMind.

Two things a governed agent needs from its model layer and did not have before:

1. Infra failures must not masquerade as model output. ``get_response`` used to
   return the connection error as if it were a completion, so an Ollama outage
   was indistinguishable from a bad answer and got audited as generated SQL.
   Callers on the governed path pass ``raise_on_error=True`` and get a typed
   ``LLMUnavailableError`` instead. The soft string return is kept as the default
   only for chat surfaces that render whatever comes back.

2. Every call is now instrumented. Ollama already hands back token counts and
   timing for free; we record them (``audit_log.log_llm_call``) and fingerprint
   the model so an audited answer names the weights that produced it.
"""
import hashlib
import json
import time

import ollama

from config import OLLAMA_MODEL, OLLAMA_MODEL_DIGEST
from modules.audit_log import log_llm_call


class LLMUnavailableError(RuntimeError):
    """The local model backend could not be reached or failed to respond.

    Distinct from a bad completion: raised so the governed path can tell an
    infrastructure outage apart from a model that answered badly.
    """


_FINGERPRINT: dict | None = None


def model_fingerprint() -> dict:
    """Best-effort identity of the model actually serving requests.

    Returns {model, digest} where digest is a stable fingerprint of the model's
    manifest/parameters so `ollama pull` changing the weights behind a tag is
    detectable in the audit trail. Cached; never raises.
    """
    global _FINGERPRINT
    if _FINGERPRINT is not None:
        return _FINGERPRINT
    fp = {"model": OLLAMA_MODEL, "digest": OLLAMA_MODEL_DIGEST or None}
    if not fp["digest"]:
        try:
            info = ollama.show(OLLAMA_MODEL)
            # ollama.show returns modelfile/parameters/details; hash whatever is
            # present into one stable short digest. Not the registry sha, but it
            # changes when the weights or parameters change, which is the point.
            basis = json.dumps(
                {
                    "details": dict(getattr(info, "details", None) or info.get("details", {}) or {}),
                    "parameters": getattr(info, "parameters", None) or info.get("parameters", ""),
                },
                sort_keys=True,
                default=str,
            )
            fp["digest"] = "sha256:" + hashlib.sha256(basis.encode()).hexdigest()[:16]
        except Exception:
            fp["digest"] = None
    _FINGERPRINT = fp
    return fp


def prompt_sha(system_prompt: str | None, prompt: str) -> str:
    """Short hash of the exact system+user prompt that produced an answer."""
    basis = f"{system_prompt or ''}\x00{prompt}"
    return "sha256:" + hashlib.sha256(basis.encode()).hexdigest()[:16]


def get_response(prompt, system_prompt=None, context=None, format=None, raise_on_error=False):
    """Get a response from the local Ollama LLM.

    Args:
        prompt: The user's question or instruction.
        system_prompt: Optional system prompt to set context.
        context: Optional list of previous messages for conversation history.
        format: Optional output format. Use "json" for structured JSON responses.
        raise_on_error: If True, raise ``LLMUnavailableError`` on a backend
            failure instead of returning the error text as a completion. The
            governed agent path uses this so an outage is never confused with a
            model answer. Defaults to False for chat surfaces.
    """
    messages = []
    if system_prompt:
        messages.append({'role': 'system', 'content': system_prompt})
    if context:
        for msg in context:
            messages.append(msg)
    messages.append({'role': 'user', 'content': prompt})

    t0 = time.perf_counter()
    try:
        kwargs = {'model': OLLAMA_MODEL, 'messages': messages}
        if format:
            kwargs['format'] = format
        response = ollama.chat(**kwargs)
        duration_ms = (time.perf_counter() - t0) * 1000
        log_llm_call(
            model=OLLAMA_MODEL,
            duration_ms=duration_ms,
            prompt_tokens=response.get('prompt_eval_count'),
            completion_tokens=response.get('eval_count'),
            digest=model_fingerprint().get('digest'),
        )
        return response['message']['content']
    except Exception as e:
        duration_ms = (time.perf_counter() - t0) * 1000
        log_llm_call(model=OLLAMA_MODEL, duration_ms=duration_ms, error=str(e),
                     digest=model_fingerprint().get('digest'))
        if raise_on_error:
            raise LLMUnavailableError(
                f"LLM backend unreachable: {e}. Ensure Ollama is running "
                f"(`ollama serve`) and '{OLLAMA_MODEL}' is pulled."
            ) from e
        return f"LLM Error: {e}. Make sure Ollama is running (`ollama serve`) and model '{OLLAMA_MODEL}' is pulled (`ollama pull {OLLAMA_MODEL}`)."


def get_json_response(prompt, system_prompt=None, context=None):
    """Get a structured JSON response from the LLM. Always returns valid JSON."""
    raw = get_response(prompt, system_prompt=system_prompt, context=context, format="json")
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {"error": "Failed to parse JSON", "raw": raw}


def get_streaming_response(prompt, system_prompt=None, context=None):
    """Get a streaming response from the local Ollama LLM."""
    messages = []
    if system_prompt:
        messages.append({'role': 'system', 'content': system_prompt})
    if context:
        for msg in context:
            messages.append(msg)
    messages.append({'role': 'user', 'content': prompt})

    try:
        stream = ollama.chat(model=OLLAMA_MODEL, messages=messages, stream=True)
        for chunk in stream:
            yield chunk['message']['content']
    except Exception as e:
        yield f"LLM Error: {e}"


def call_with_tools(prompt, tools, system_prompt=None):
    """Call the LLM with function/tool definitions. Returns the tool call the LLM chose.

    Args:
        prompt: The user's question.
        tools: List of tool definitions (OpenAI-compatible format).
        system_prompt: Optional system prompt.

    Returns:
        dict with 'tool_calls' if the LLM chose a function, or 'content' if it responded directly.
    """
    messages = []
    if system_prompt:
        messages.append({'role': 'system', 'content': system_prompt})
    messages.append({'role': 'user', 'content': prompt})

    try:
        response = ollama.chat(
            model=OLLAMA_MODEL,
            messages=messages,
            tools=tools,
        )
        msg = response['message']
        if msg.get('tool_calls'):
            return {
                'tool_calls': [
                    {
                        'function': tc['function']['name'],
                        'arguments': tc['function']['arguments'],
                    }
                    for tc in msg['tool_calls']
                ]
            }
        return {'content': msg.get('content', '')}
    except Exception as e:
        return {'error': str(e)}


def get_embeddings(text, model="nomic-embed-text"):
    """Get vector embeddings for text using Ollama's embedding models.

    Args:
        text: String or list of strings to embed.
        model: Embedding model name (default: nomic-embed-text).

    Returns:
        List of embedding vectors. Returns an empty list on failure so callers
        that expect a list do not receive an error dict where they iterate.
    """
    try:
        if isinstance(text, str):
            text = [text]
        response = ollama.embed(model=model, input=text)
        return response['embeddings']
    except Exception:
        return []


FACTORY_SYSTEM_PROMPT = """You are OpsMind, a factory AI. Be concise (2-4 sentences). Use UK units (kg, GBP). Flag problems. Reference BRC/HACCP for compliance. Never make up data."""


# Tool definitions for OpsMind function calling (Level 3)
OPSMIND_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_production_data",
            "description": "Get production output, waste, and yield data for a product over a time period",
            "parameters": {
                "type": "object",
                "properties": {
                    "product": {"type": "string", "description": "Product name or species (e.g., salmon, cod)"},
                    "days": {"type": "integer", "description": "Number of days to look back (default: 7)"}
                },
                "required": ["product"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_temperature_logs",
            "description": "Get temperature readings and excursions for a storage location",
            "parameters": {
                "type": "object",
                "properties": {
                    "location": {"type": "string", "description": "Storage location name (e.g., cold storage, chiller 1)"}
                },
                "required": ["location"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_order_status",
            "description": "Get order information for a customer or product",
            "parameters": {
                "type": "object",
                "properties": {
                    "customer": {"type": "string", "description": "Customer name or code"},
                    "product": {"type": "string", "description": "Product name (optional)"}
                },
                "required": ["customer"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_staff_hours",
            "description": "Get employee working hours and overtime data",
            "parameters": {
                "type": "object",
                "properties": {
                    "employee": {"type": "string", "description": "Employee name (optional, omit for all staff)"},
                    "period": {"type": "string", "description": "Time period: this_week, last_week, this_month"}
                },
                "required": []
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "check_compliance",
            "description": "Run compliance checks: batch traceability, allergen matrix, temperature excursions",
            "parameters": {
                "type": "object",
                "properties": {
                    "check_type": {"type": "string", "description": "Type: traceability, allergens, temperature, all"},
                    "batch_code": {"type": "string", "description": "Batch code to trace (for traceability checks)"}
                },
                "required": ["check_type"]
            }
        }
    },
]

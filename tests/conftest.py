"""Test-time stubs for heavy optional deps that are not needed for logic tests.

Only stubs a module when it is genuinely absent, so a full install still runs
against the real libraries. streamlit (UI) and ollama (network LLM client) are
never exercised by the offline graph/validator tests.
"""
import importlib.machinery
import importlib.util
import sys
import types


def _missing(name: str) -> bool:
    return importlib.util.find_spec(name) is None


def _register(mod: types.ModuleType) -> None:
    # A real spec so importlib.util.find_spec(name) keeps working for other tests.
    mod.__spec__ = importlib.machinery.ModuleSpec(mod.__name__, loader=None)
    sys.modules[mod.__name__] = mod


if _missing("streamlit"):
    st = types.ModuleType("streamlit")

    def _identity_decorator(*dargs, **dkwargs):
        # Supports both @st.cache_data and @st.cache_data(ttl=...)
        if len(dargs) == 1 and callable(dargs[0]) and not dkwargs:
            return dargs[0]

        def wrap(fn):
            return fn

        return wrap

    st.cache_data = _identity_decorator
    st.cache_resource = _identity_decorator
    st.secrets = {}
    _register(st)


if _missing("ollama"):
    ol = types.ModuleType("ollama")
    ol.chat = lambda *a, **k: {"message": {"content": ""}}
    ol.show = lambda *a, **k: {}
    ol.embed = lambda *a, **k: {"embeddings": []}
    _register(ol)

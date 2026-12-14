from functools import wraps

import pytest


class _ReplayRawResponse:
    """Adapter exposing .parse() when llm-replay returns a parsed ChatCompletion directly."""

    def __init__(self, parsed):
        self._parsed = parsed
        self.headers = {}
        self.http_response = None

    def parse(self):
        return self._parsed


@pytest.fixture(autouse=True, scope="session")
def _patch_openai_raw_response_for_llm_replay():
    try:
        from openai.resources.chat.completions import AsyncCompletionsWithRawResponse
    except ImportError:
        return

    orig_init = AsyncCompletionsWithRawResponse.__init__

    @wraps(orig_init)
    def init_wrapper(self, completions):
        orig_init(self, completions)

        @wraps(completions.create)
        async def create_wrapper(*args, **kwargs):
            extra_headers = kwargs.get("extra_headers")
            if isinstance(extra_headers, dict) and "X-Stainless-Raw-Response" in extra_headers:
                extra_headers = {
                    k: v for k, v in extra_headers.items() if k != "X-Stainless-Raw-Response"
                }
                if extra_headers:
                    kwargs["extra_headers"] = extra_headers
                else:
                    kwargs.pop("extra_headers", None)
            res = await completions.create(*args, **kwargs)
            return res if hasattr(res, "parse") else _ReplayRawResponse(res)

        self.create = create_wrapper

    AsyncCompletionsWithRawResponse.__init__ = init_wrapper

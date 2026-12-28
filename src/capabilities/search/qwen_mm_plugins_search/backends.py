"""Pluggable text-search and page-extraction backends.

The public MCP tool schemas stay provider-neutral. ``QWEN_MM_SEARCH_BACKEND``
can pin the transport at call time; otherwise configured keys are discovered in
the order Serper, Tavily, Exa, Serply, Keenable, SearchApi. This module normalizes provider responses into
the legacy Serper-shaped fields consumed by the tool formatters.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

SUPPORTED_BACKENDS = ("serper", "exa", "tavily", "serply", "keenable", "searchapi")
AUTO_BACKEND_PRIORITY = ("serper", "tavily", "exa", "serply", "keenable", "searchapi")
BACKEND_KEY_ENVS = {
    "serper": "SERPER_API_KEY",
    "exa": "EXA_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "serply": "SERPLY_API_KEY",
    "keenable": "KEENABLE_API_KEY",
    "searchapi": "SEARCHAPI_API_KEY",
}
# Backends that also answer without a key when selected explicitly; a key only raises rate limits.
KEYLESS_BACKENDS = ("keenable",)
# Backends that return search results only and have no page-extraction endpoint for web_extractor.
SEARCH_ONLY_BACKENDS = ("searchapi",)

EXA_BASE = "https://api.exa.ai"
TAVILY_BASE = "https://api.tavily.com"
SERPLY_BASE = "https://api.serply.io"  # API reference: https://serply.io/docs
KEENABLE_BASE = "https://api.keenable.ai"  # API reference: https://docs.keenable.ai/api-reference
KEENABLE_APP_TITLE = "Qwen-MM-Plugins"  # X-Keenable-Title app label, required on keyless calls
SEARCHAPI_BASE = "https://www.searchapi.io"  # API reference: https://www.searchapi.io/docs/google
SEARCHAPI_NO_RESULTS_ERROR = "Google didn't return any results."  # HTTP 200 body of an empty Google page
SEARCHAPI_RESULT_LIMIT = 10
DEFAULT_TIMEOUT = 60
DEFAULT_MAX_RETRIES = 5
SEARCH_SNIPPET_LIMIT = 1000
EXTRACT_CONTENT_LIMIT = 8000
_BACKOFF_CAP_SECONDS = 10


def resolve_backend() -> str:
    """Return an explicit backend, or auto-select the first configured key."""
    from shared.env import get_choice_env, get_env

    selected = get_choice_env("QWEN_MM_SEARCH_BACKEND")
    if selected and selected != "auto":
        return selected

    for backend in AUTO_BACKEND_PRIORITY:
        if get_env(BACKEND_KEY_ENVS[backend]):
            return backend

    # Preserve the long-standing missing-key error when no provider is configured.
    return "serper"


def backend_error(backend: str) -> str | None:
    """Return a user-facing error for an unsupported backend, otherwise ``None``."""
    if backend in SUPPORTED_BACKENDS:
        return None
    choices = ", ".join(SUPPORTED_BACKENDS)
    return f"unsupported search backend {backend!r}. Set QWEN_MM_SEARCH_BACKEND to one of: {choices}."


def resolve_api_key(arguments: dict[str, Any], backend: str) -> str:
    """Explicit ``api_key`` argument, then the selected backend's environment key."""
    from shared.env import get_env

    explicit = arguments.get("api_key")
    env_name = BACKEND_KEY_ENVS.get(backend)
    return explicit or (get_env(env_name) if env_name else None) or ""


def missing_key_error(backend: str) -> str:
    """Return the missing-key message for a validated backend name."""
    env_name = BACKEND_KEY_ENVS[backend]
    return f"no API key for {backend}. Set {env_name} or pass api_key."


def extraction_error(backend: str) -> str | None:
    """Return a user-facing error when a validated backend cannot extract pages, otherwise ``None``."""
    if backend not in SEARCH_ONLY_BACKENDS:
        return None
    choices = ", ".join(b for b in SUPPORTED_BACKENDS if b not in SEARCH_ONLY_BACKENDS)
    return (
        f"{backend} supports web_search only and has no page extraction. "
        f"Set QWEN_MM_SEARCH_BACKEND to one of: {choices} to use web_extractor."
    )


class SearchBackendError(RuntimeError):
    """A search request that failed (rejected key, quota, network): not an empty result."""


def _retryable(error: Exception) -> bool:
    """Transient failures: no HTTP status (timeouts, connection errors), 408, 429 and 5xx."""
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    return not isinstance(status, int) or status in (408, 429) or status >= 500


def _with_retries(send: Callable[[], Any], *, max_retries: int) -> Any:
    """Run one HTTP call with the same transient retry policy used by the Serper client."""
    import requests

    from shared.retry import retry_call

    try:
        return retry_call(
            send,
            attempts=max_retries,
            mode="exp",
            cap=_BACKOFF_CAP_SECONDS,
            should_retry=_retryable,
            on_exhausted="none",
            log=log,
        )
    except requests.HTTPError:
        return None


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any] | None:
    """POST JSON and decode a JSON response body."""
    import requests

    request_headers = {"Content-Type": "application/json", **headers}

    def _post() -> dict[str, Any]:
        response = requests.post(url, json=payload, headers=request_headers, timeout=timeout)
        response.raise_for_status()
        return response.json()

    return _with_retries(_post, max_retries=max_retries)


def _get_json(
    url: str,
    params: dict[str, Any],
    headers: dict[str, str],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict[str, Any] | None:
    """GET with query parameters and decode a JSON response body (Serply search is a GET API)."""
    import requests

    def _get() -> dict[str, Any]:
        response = requests.get(url, params=params, headers=headers, timeout=timeout)
        response.raise_for_status()
        return response.json()

    return _with_retries(_get, max_retries=max_retries)


def _post_text(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    max_retries: int = DEFAULT_MAX_RETRIES,
    timeout: int = DEFAULT_TIMEOUT,
) -> str | None:
    """POST JSON and return the raw response text (Serply page fetches return markdown, not JSON)."""
    import requests

    request_headers = {"Content-Type": "application/json", **headers}

    def _post() -> str:
        response = requests.post(url, json=payload, headers=request_headers, timeout=timeout)
        response.raise_for_status()
        return response.text

    return _with_retries(_post, max_retries=max_retries)


def _keenable_route(endpoint: str, api_key: str) -> tuple[str, dict[str, str]]:
    """Keyed calls use ``/v1/<endpoint>``; without a key, the keyless ``/v1/<endpoint>/public`` route."""
    headers = {"X-Keenable-Title": KEENABLE_APP_TITLE}
    if api_key:
        return f"{KEENABLE_BASE}/v1/{endpoint}", {**headers, "X-API-Key": api_key}
    return f"{KEENABLE_BASE}/v1/{endpoint}/public", headers


def _searchapi_get(params: dict[str, Any], api_key: str) -> dict[str, Any]:
    """GET SearchApi's Google engine; a failed request raises ``SearchBackendError`` instead of looking empty.

    The message names the setting to fix and never carries the key, the request or the raw exception.
    """
    import requests

    from shared.retry import retry_call

    def _get() -> dict[str, Any]:
        response = requests.get(
            f"{SEARCHAPI_BASE}/api/v1/search",
            params=params,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=DEFAULT_TIMEOUT,
        )
        response.raise_for_status()
        return response.json()

    try:
        data = retry_call(
            _get,
            attempts=DEFAULT_MAX_RETRIES,
            mode="exp",
            cap=_BACKOFF_CAP_SECONDS,
            should_retry=_retryable,
            on_exhausted="raise",
            log=log,
        )
    except requests.HTTPError as error:
        status = getattr(error.response, "status_code", None)
        if status in (401, 403):
            raise SearchBackendError(
                f"SearchApi rejected the API key (HTTP {status}). Check SEARCHAPI_API_KEY."
            ) from None
        if status == 429:
            raise SearchBackendError(
                "SearchApi rate limit or plan quota reached (HTTP 429). Retry later or check the plan."
            ) from None
        raise SearchBackendError(f"SearchApi request failed (HTTP {status}).") from None
    except requests.RequestException as error:
        raise SearchBackendError(
            f"SearchApi request failed ({type(error).__name__}). Check the network connection and retry."
        ) from None
    if not isinstance(data, dict):
        raise SearchBackendError("SearchApi returned an unexpected response body.")
    # Zero results: HTTP 200 with a fixed ``error`` message and no ``organic_results``.
    # Any other ``error`` on a 200 is a failed search, not an empty one.
    error = data.get("error")
    if error and error != SEARCHAPI_NO_RESULTS_ERROR:
        raise SearchBackendError(f"SearchApi returned an error: {error}")
    return data


def _normalized_result(
    doc: dict[str, Any],
    *,
    url_key: str,
    snippet_key: str,
    date_key: str,
) -> dict[str, Any]:
    """Map one provider result onto the legacy formatter's common fields."""
    return {
        "link": doc.get(url_key, ""),
        "title": doc.get("title") or "N/A",
        "snippet": doc.get(snippet_key) or "N/A",
        "date": doc.get(date_key) or "N/A",
    }


def search_text(query: str, backend: str, api_key: str) -> list[dict[str, Any]]:
    """Search one query and return normalized ``link/title/snippet/date`` results."""
    if backend == "serper":
        from qwen_mm_plugins_search.serper import post_serper

        data = post_serper(
            "search",
            {"q": query, "gl": "us", "hl": "en", "location": "United States", "num": 10},
            api_key,
            max_retries=10,
        )
        return [
            _normalized_result(doc, url_key="link", snippet_key="snippet", date_key="date")
            for doc in (data or {}).get("organic", [])
        ]

    if backend == "exa":
        data = _post_json(
            f"{EXA_BASE}/search",
            {
                "query": query,
                "numResults": 10,
                "contents": {"text": {"maxCharacters": SEARCH_SNIPPET_LIMIT}},
            },
            {"x-api-key": api_key},
            max_retries=10,
        )
        return [
            _normalized_result(doc, url_key="url", snippet_key="text", date_key="publishedDate")
            for doc in (data or {}).get("results", [])
        ]

    if backend == "tavily":
        data = _post_json(
            f"{TAVILY_BASE}/search",
            {"query": query, "search_depth": "basic", "max_results": 10, "include_answer": False},
            {"Authorization": f"Bearer {api_key}"},
            max_retries=10,
        )
        return [
            _normalized_result(doc, url_key="url", snippet_key="content", date_key="published_date")
            for doc in (data or {}).get("results", [])
        ]

    if backend == "serply":
        data = _get_json(
            f"{SERPLY_BASE}/v1/search/",
            {"q": query, "num": 10, "hl": "en", "gl": "us"},
            {"X-Api-Key": api_key},
            max_retries=10,
        )
        return [
            _normalized_result(doc, url_key="link", snippet_key="description", date_key="date")
            for doc in (data or {}).get("results", [])
        ]

    if backend == "keenable":
        endpoint, headers = _keenable_route("search", api_key)
        data = _post_json(endpoint, {"query": query, "max_results": 10}, headers, max_retries=10)
        # ``snippet`` holds the page text (``description`` is empty); ``published_at`` is present only when known.
        return [
            _normalized_result(
                {**doc, "snippet": (doc.get("snippet") or "")[:SEARCH_SNIPPET_LIMIT]},
                url_key="url",
                snippet_key="snippet",
                date_key="published_at",
            )
            for doc in (data or {}).get("results", [])
        ]

    if backend == "searchapi":
        # ``num`` is not sent: Google phased it out and the page is always up to 10 rows; trim locally.
        data = _searchapi_get({"engine": "google", "q": query, "hl": "en", "gl": "us"}, api_key)
        results = []
        for doc in data.get("organic_results", [])[:SEARCHAPI_RESULT_LIMIT]:
            # Only these fields reach the model: ``favicon``/``thumbnail`` (often base64 data URLs) stay out.
            result = _normalized_result(doc, url_key="link", snippet_key="snippet", date_key="date")
            link = result["link"]
            if link and not doc.get("title"):
                result["title"] = link
            # Google serves some rows as opaque ``google.com/goto?url=`` redirects; the publisher is in ``domain``.
            domain = doc.get("domain")
            if domain and "google.com/goto" in link:
                result["snippet"] = f"[{domain}] {result['snippet']}"
            results.append(result)
        return results

    raise ValueError(backend_error(backend))


def extract_page(url: str, backend: str, api_key: str) -> str:
    """Extract one page as markdown/text, or return an error/empty-content note."""
    if error := extraction_error(backend):
        raise ValueError(error)

    if backend == "serper":
        from qwen_mm_plugins_search.serper import post_serper

        data = post_serper("scrape", {"url": url, "includeMarkdown": True}, api_key, max_retries=3)
        if data is None:
            return f"Error scraping {url}"
        return data.get("markdown") or data.get("text") or "No content extracted."

    if backend == "exa":
        data = _post_json(
            f"{EXA_BASE}/contents",
            {"urls": [url], "text": {"maxCharacters": EXTRACT_CONTENT_LIMIT}},
            {"x-api-key": api_key},
            max_retries=3,
        )
        statuses = (data or {}).get("statuses", [])
        if statuses and statuses[0].get("status") != "success":
            return f"Error scraping {url}"
        results = (data or {}).get("results", [])
        if not results:
            return f"Error scraping {url}"
        return results[0].get("text") or "No content extracted."

    if backend == "tavily":
        data = _post_json(
            f"{TAVILY_BASE}/extract",
            {"urls": [url], "format": "markdown"},
            {"Authorization": f"Bearer {api_key}"},
            max_retries=3,
        )
        results = (data or {}).get("results", [])
        if not results:
            return f"Error scraping {url}"
        return results[0].get("raw_content") or "No content extracted."

    if backend == "serply":
        text = _post_text(
            f"{SERPLY_BASE}/v1/request",
            {"url": url, "method": "GET", "response_type": "markdown"},
            {"X-Api-Key": api_key},
            max_retries=3,
        )
        if text is None:
            return f"Error scraping {url}"
        return text.strip() or "No content extracted."

    if backend == "keenable":
        endpoint, headers = _keenable_route("fetch", api_key)
        data = _get_json(endpoint, {"url": url}, headers, max_retries=3)
        if data is None:
            return f"Error scraping {url}"
        return data.get("content") or "No content extracted."

    raise ValueError(backend_error(backend))

"""Offline contract tests for the Serper / Exa / Tavily / Serply / Keenable / SearchApi search adapters."""

from __future__ import annotations

from typing import Any

import pytest

pytest.importorskip("mcp")

import shared.env as shared_env  # noqa: E402
from qwen_mm_plugins_search import backends, serper  # noqa: E402


def _fake_env(values):
    return lambda name, default=None: (
        (values.get(name) or "").strip() or ("auto" if name == "QWEN_MM_SEARCH_BACKEND" else default)
    )


def test_explicit_backend_is_normalized_and_does_not_fallback(monkeypatch):
    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "  TAVILY  ", "SERPER_API_KEY": "serper-key"}),
    )
    assert backends.resolve_backend() == "tavily"

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "serper", "TAVILY_API_KEY": "tavily-key"}),
    )
    assert backends.resolve_backend() == "serper"


@pytest.mark.parametrize(
    "values,expected",
    [
        (
            {"SERPER_API_KEY": "s", "TAVILY_API_KEY": "t", "EXA_API_KEY": "e"},
            "serper",
        ),
        ({"TAVILY_API_KEY": "t", "EXA_API_KEY": "e"}, "tavily"),
        ({"EXA_API_KEY": "e"}, "exa"),
        ({"EXA_API_KEY": "e", "SERPLY_API_KEY": "p"}, "exa"),
        ({"SERPLY_API_KEY": "p"}, "serply"),
        ({"SERPLY_API_KEY": "p", "KEENABLE_API_KEY": "k"}, "serply"),
        ({"KEENABLE_API_KEY": "k"}, "keenable"),
        ({"KEENABLE_API_KEY": "k", "SEARCHAPI_API_KEY": "a"}, "keenable"),
        ({"SEARCHAPI_API_KEY": "a"}, "searchapi"),
        ({}, "serper"),
    ],
)
def test_automatic_backend_priority(monkeypatch, values, expected):
    monkeypatch.setattr(shared_env, "get_env", _fake_env(values))
    assert backends.resolve_backend() == expected


@pytest.mark.parametrize("selector", ["", "   ", "auto", " AUTO "])
def test_blank_or_auto_selector_uses_configured_keys(monkeypatch, selector):
    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": selector, "TAVILY_API_KEY": "tavily-key"}),
    )
    assert backends.resolve_backend() == "tavily"


@pytest.mark.parametrize(
    "backend,env_name",
    [
        ("serper", "SERPER_API_KEY"),
        ("exa", "EXA_API_KEY"),
        ("tavily", "TAVILY_API_KEY"),
        ("serply", "SERPLY_API_KEY"),
        ("keenable", "KEENABLE_API_KEY"),
        ("searchapi", "SEARCHAPI_API_KEY"),
    ],
)
def test_backend_specific_key_resolution_and_explicit_override(monkeypatch, backend, env_name):
    seen = []

    def fake_get_env(name, default=None):
        seen.append(name)
        return "env-key"

    monkeypatch.setattr(shared_env, "get_env", fake_get_env)
    assert backends.resolve_api_key({}, backend) == "env-key"
    assert seen == [env_name]

    seen.clear()
    assert backends.resolve_api_key({"api_key": "explicit"}, backend) == "explicit"
    assert seen == []


def test_invalid_backend_message_lists_choices():
    error = backends.backend_error("other")
    assert error and "serper, exa, tavily, serply, keenable, searchapi" in error
    assert backends.backend_error("exa") is None


def test_shared_config_catalog_lists_backend_selector_and_keys():
    fields = {key: (secret, default) for key, secret, _group, default, _description in shared_env.config_catalog()}
    assert fields["QWEN_MM_SEARCH_BACKEND"] == (False, "auto")
    assert fields["SERPER_API_KEY"] == (True, "")
    assert fields["EXA_API_KEY"] == (True, "")
    assert fields["TAVILY_API_KEY"] == (True, "")
    assert fields["SERPLY_API_KEY"] == (True, "")
    assert fields["KEENABLE_API_KEY"] == (True, "")
    assert fields["SEARCHAPI_API_KEY"] == (True, "")


def test_serper_search_adapter_normalizes_results(monkeypatch):
    calls = []

    def fake_post(path, payload, api_key, **kwargs):
        calls.append((path, payload, api_key, kwargs))
        return {"organic": [{"link": "https://s", "title": "S", "snippet": "body", "date": "today"}]}

    monkeypatch.setattr(serper, "post_serper", fake_post)
    docs = backends.search_text("q", "serper", "key")

    assert docs == [{"link": "https://s", "title": "S", "snippet": "body", "date": "today"}]
    assert calls[0][0] == "search"
    assert calls[0][1]["q"] == "q" and calls[0][1]["num"] == 10


@pytest.mark.parametrize(
    "backend,response,expected,url_suffix,expected_header,payload_checks",
    [
        (
            "exa",
            {"results": [{"url": "https://e", "title": "E", "text": "exa body", "publishedDate": "2026"}]},
            {"link": "https://e", "title": "E", "snippet": "exa body", "date": "2026"},
            "/search",
            ("x-api-key", "key"),
            {
                "query": "q",
                "numResults": 10,
                "contents": {"text": {"maxCharacters": backends.SEARCH_SNIPPET_LIMIT}},
            },
        ),
        (
            "tavily",
            {"results": [{"url": "https://t", "title": "T", "content": "tavily body"}]},
            {"link": "https://t", "title": "T", "snippet": "tavily body", "date": "N/A"},
            "/search",
            ("Authorization", "Bearer key"),
            {"query": "q", "search_depth": "basic", "max_results": 10, "include_answer": False},
        ),
    ],
)
def test_non_serper_search_adapters(
    monkeypatch,
    backend,
    response,
    expected,
    url_suffix,
    expected_header,
    payload_checks,
):
    calls: list[tuple[str, dict[str, Any], dict[str, str], dict[str, Any]]] = []

    def fake_post(url, payload, headers, **kwargs):
        calls.append((url, payload, headers, kwargs))
        return response

    monkeypatch.setattr(backends, "_post_json", fake_post)
    docs = backends.search_text("q", backend, "key")

    assert docs == [expected]
    url, payload, headers, kwargs = calls[0]
    assert url.endswith(url_suffix)
    assert headers[expected_header[0]] == expected_header[1]
    assert payload == payload_checks
    assert kwargs["max_retries"] == 10


@pytest.mark.parametrize(
    "backend,response,expected,url_suffix,expected_header,expected_payload",
    [
        (
            "exa",
            {"results": [{"url": "https://e", "text": "exa page"}]},
            "exa page",
            "/contents",
            ("x-api-key", "key"),
            {"urls": ["https://page"], "text": {"maxCharacters": backends.EXTRACT_CONTENT_LIMIT}},
        ),
        (
            "tavily",
            {"results": [{"url": "https://page", "raw_content": "tavily page"}]},
            "tavily page",
            "/extract",
            ("Authorization", "Bearer key"),
            {"urls": ["https://page"], "format": "markdown"},
        ),
    ],
)
def test_non_serper_extraction_adapters(
    monkeypatch,
    backend,
    response,
    expected,
    url_suffix,
    expected_header,
    expected_payload,
):
    calls = []

    def fake_post(url, payload, headers, **kwargs):
        calls.append((url, payload, headers, kwargs))
        return response

    monkeypatch.setattr(backends, "_post_json", fake_post)
    assert backends.extract_page("https://page", backend, "key") == expected

    url, payload, headers, kwargs = calls[0]
    assert url.endswith(url_suffix)
    assert headers[expected_header[0]] == expected_header[1]
    assert payload == expected_payload
    assert kwargs["max_retries"] == 3


@pytest.mark.parametrize("backend", ["exa", "tavily"])
def test_extraction_empty_result_is_reported(monkeypatch, backend):
    monkeypatch.setattr(backends, "_post_json", lambda *_a, **_k: {"results": []})
    assert backends.extract_page("https://page", backend, "key") == "Error scraping https://page"


def test_exa_extraction_checks_per_url_status(monkeypatch):
    monkeypatch.setattr(
        backends,
        "_post_json",
        lambda *_a, **_k: {
            "results": [{"text": "stale"}],
            "statuses": [{"id": "https://page", "status": "error"}],
        },
    )
    assert backends.extract_page("https://page", "exa", "key") == "Error scraping https://page"


def test_serply_search_adapter_uses_get_and_normalizes_results(monkeypatch):
    calls = []

    def fake_get(url, params, headers, **kwargs):
        calls.append((url, params, headers, kwargs))
        return {"results": [{"link": "https://p", "title": "P", "description": "serply body"}]}

    monkeypatch.setattr(backends, "_get_json", fake_get)
    docs = backends.search_text("q", "serply", "key")

    assert docs == [{"link": "https://p", "title": "P", "snippet": "serply body", "date": "N/A"}]
    url, params, headers, kwargs = calls[0]
    assert url == f"{backends.SERPLY_BASE}/v1/search/"
    assert params["q"] == "q" and params["num"] == 10
    assert headers["X-Api-Key"] == "key"
    assert kwargs["max_retries"] == 10


def test_serply_search_adapter_handles_failed_request(monkeypatch):
    monkeypatch.setattr(backends, "_get_json", lambda *_a, **_k: None)
    assert backends.search_text("q", "serply", "key") == []


def test_serply_extraction_adapter_returns_markdown_text(monkeypatch):
    calls = []

    def fake_post(url, payload, headers, **kwargs):
        calls.append((url, payload, headers, kwargs))
        return "# Page\n\nbody\n"

    monkeypatch.setattr(backends, "_post_text", fake_post)
    assert backends.extract_page("https://page", "serply", "key") == "# Page\n\nbody"

    url, payload, headers, kwargs = calls[0]
    assert url == f"{backends.SERPLY_BASE}/v1/request"
    assert payload == {"url": "https://page", "method": "GET", "response_type": "markdown"}
    assert headers["X-Api-Key"] == "key"
    assert kwargs["max_retries"] == 3


@pytest.mark.parametrize(
    "response,expected",
    [(None, "Error scraping https://page"), ("", "No content extracted."), ("  \n", "No content extracted.")],
)
def test_serply_extraction_failure_and_empty_body_are_reported(monkeypatch, response, expected):
    monkeypatch.setattr(backends, "_post_text", lambda *_a, **_k: response)
    assert backends.extract_page("https://page", "serply", "key") == expected


@pytest.mark.parametrize(
    "api_key,path,key_header",
    [("key", "/v1/search", {"X-API-Key": "key"}), ("", "/v1/search/public", {})],
)
def test_keenable_search_adapter_routes_by_key_and_normalizes_results(monkeypatch, api_key, path, key_header):
    calls = []
    long_text = "k" * (backends.SEARCH_SNIPPET_LIMIT + 50)

    def fake_post(url, payload, headers, **kwargs):
        calls.append((url, payload, headers, kwargs))
        return {
            "results": [
                {
                    "url": "https://k",
                    "title": "K",
                    "description": "",
                    "snippet": long_text,
                    "published_at": "2026-10-30T00:00:00Z",
                    "acquired_at": "2026",
                },
                {"url": "https://k2", "title": "", "description": "", "snippet": ""},
            ]
        }

    monkeypatch.setattr(backends, "_post_json", fake_post)
    docs = backends.search_text("q", "keenable", api_key)

    assert docs == [
        {
            "link": "https://k",
            "title": "K",
            "snippet": "k" * backends.SEARCH_SNIPPET_LIMIT,
            "date": "2026-10-30T00:00:00Z",
        },
        {"link": "https://k2", "title": "N/A", "snippet": "N/A", "date": "N/A"},
    ]
    url, payload, headers, kwargs = calls[0]
    assert url == f"{backends.KEENABLE_BASE}{path}"
    assert payload == {"query": "q", "max_results": 10}
    assert headers == {"X-Keenable-Title": "Qwen-MM-Plugins", **key_header}
    assert kwargs["max_retries"] == 10


def test_keenable_search_adapter_handles_failed_request(monkeypatch):
    monkeypatch.setattr(backends, "_post_json", lambda *_a, **_k: None)
    assert backends.search_text("q", "keenable", "") == []


@pytest.mark.parametrize(
    "api_key,path,key_header",
    [("key", "/v1/fetch", {"X-API-Key": "key"}), ("", "/v1/fetch/public", {})],
)
def test_keenable_extraction_adapter_routes_by_key_and_returns_markdown(monkeypatch, api_key, path, key_header):
    calls = []

    def fake_get(url, params, headers, **kwargs):
        calls.append((url, params, headers, kwargs))
        return {"url": "https://page", "title": "Page", "content": "# Page\n\nbody", "description": ""}

    monkeypatch.setattr(backends, "_get_json", fake_get)
    assert backends.extract_page("https://page", "keenable", api_key) == "# Page\n\nbody"

    url, params, headers, kwargs = calls[0]
    assert url == f"{backends.KEENABLE_BASE}{path}"
    assert params == {"url": "https://page"}
    assert headers == {"X-Keenable-Title": "Qwen-MM-Plugins", **key_header}
    assert kwargs["max_retries"] == 3


@pytest.mark.parametrize(
    "response,expected",
    [(None, "Error scraping https://page"), ({"content": ""}, "No content extracted.")],
)
def test_keenable_extraction_failure_and_empty_body_are_reported(monkeypatch, response, expected):
    monkeypatch.setattr(backends, "_get_json", lambda *_a, **_k: response)
    assert backends.extract_page("https://page", "keenable", "") == expected


def test_selected_keenable_runs_keyless_through_the_tools(monkeypatch):
    from qwen_mm_plugins_search.tools import web_extractor, web_search

    monkeypatch.setattr(shared_env, "get_env", _fake_env({"QWEN_MM_SEARCH_BACKEND": "keenable"}))
    calls = []

    def fake_post(url, payload, headers, **kwargs):
        calls.append((url, headers))
        return {"results": [{"url": "https://k", "title": "K", "snippet": "body"}]}

    def fake_get(url, params, headers, **kwargs):
        calls.append((url, headers))
        return {"content": "# Page"}

    monkeypatch.setattr(backends, "_post_json", fake_post)
    monkeypatch.setattr(backends, "_get_json", fake_get)

    assert "[1] https://k" in web_search.handle({"queries": ["q"]})[0]["text"]
    assert "# Page" in web_extractor.handle({"urls": ["https://page"], "goal": ""})[0]["text"]
    assert [url for url, _headers in calls] == [
        f"{backends.KEENABLE_BASE}/v1/search/public",
        f"{backends.KEENABLE_BASE}/v1/fetch/public",
    ]
    assert all("X-API-Key" not in headers for _url, headers in calls)


def test_keyed_backends_still_report_a_missing_key(monkeypatch):
    from qwen_mm_plugins_search.tools import web_search

    monkeypatch.setattr(shared_env, "get_env", _fake_env({"QWEN_MM_SEARCH_BACKEND": "serply"}))
    monkeypatch.setattr(backends, "_get_json", lambda *_a, **_k: pytest.fail("no request without a key"))
    assert "no API key for serply" in web_search.handle({"queries": ["q"]})[0]["text"]


class _FakeResponse:
    def __init__(self, status: int, payload: Any):
        self.status_code = status
        self._payload = payload

    def raise_for_status(self):
        import requests

        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self):
        return self._payload


def _fake_searchapi(monkeypatch, responses, calls=None):
    """Serve ``responses`` (status/payload pairs or exceptions) to ``requests.get`` in order; no backoff sleeps."""
    import requests

    import shared.retry as shared_retry

    queue = list(responses)

    def fake_get(url, params=None, headers=None, timeout=None, **_kwargs):
        if calls is not None:
            calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return _FakeResponse(*item)

    monkeypatch.setattr(requests, "get", fake_get)
    monkeypatch.setattr(shared_retry.time, "sleep", lambda _s: None)


_SEARCHAPI_PAGE = {
    "search_metadata": {"status": "Success"},
    "organic_results": [
        {
            "position": 1,
            "title": "A",
            "link": "https://a.example/page",
            "domain": "a.example",
            "snippet": "searchapi body",
            "date": "Nov 3, 2026",
            "favicon": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk",
            "thumbnail": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgK",
        },
        {
            "position": 2,
            "link": "https://www.google.com/goto?url=opaque-token",
            "domain": "b.example",
            "snippet": "redirected row",
            "favicon": "data:image/png;base64,iVBORw0KGgo",
        },
    ],
}


def test_searchapi_search_adapter_sends_bearer_get_and_normalizes_results(monkeypatch):
    calls = []
    _fake_searchapi(monkeypatch, [(200, _SEARCHAPI_PAGE)], calls)
    docs = backends.search_text("q", "searchapi", "key")

    assert docs == [
        {"link": "https://a.example/page", "title": "A", "snippet": "searchapi body", "date": "Nov 3, 2026"},
        # No title: the link stands in. A ``google.com/goto`` redirect keeps its link; the publisher
        # comes from ``domain`` in front of the snippet.
        {
            "link": "https://www.google.com/goto?url=opaque-token",
            "title": "https://www.google.com/goto?url=opaque-token",
            "snippet": "[b.example] redirected row",
            "date": "N/A",
        },
    ]
    assert len(calls) == 1
    assert calls[0]["url"] == f"{backends.SEARCHAPI_BASE}/api/v1/search"
    assert calls[0]["params"] == {"engine": "google", "q": "q", "hl": "en", "gl": "us"}
    assert "num" not in calls[0]["params"]
    assert calls[0]["headers"] == {"Authorization": "Bearer key"}
    assert calls[0]["timeout"] == backends.DEFAULT_TIMEOUT


def test_searchapi_search_adapter_trims_to_ten_rows(monkeypatch):
    rows = [{"title": f"T{i}", "link": f"https://e.example/{i}", "snippet": "s"} for i in range(12)]
    _fake_searchapi(monkeypatch, [(200, {"organic_results": rows})])
    docs = backends.search_text("q", "searchapi", "key")
    assert [d["link"] for d in docs] == [f"https://e.example/{i}" for i in range(10)]


def test_searchapi_base64_images_never_reach_the_tool_text(monkeypatch):
    from qwen_mm_plugins_search.tools import web_search

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    _fake_searchapi(monkeypatch, [(200, _SEARCHAPI_PAGE)])
    text = web_search.handle({"queries": ["q"]})[0]["text"]

    assert "[1] https://a.example/page" in text and "Snippet: searchapi body" in text and "Date: Nov 3, 2026" in text
    assert "[2] https://www.google.com/goto?url=opaque-token" in text and "Snippet: [b.example] redirected row" in text
    assert "data:image" not in text and "base64" not in text and "favicon" not in text and "thumbnail" not in text


@pytest.mark.parametrize(
    "payload",
    [
        {"search_metadata": {"status": "Success"}, "error": "Google didn't return any results."},
        {"search_metadata": {"status": "Success"}},
    ],
)
def test_searchapi_zero_results_are_empty_not_an_error(monkeypatch, payload):
    from qwen_mm_plugins_search.tools import web_search

    _fake_searchapi(monkeypatch, [(200, payload)])
    assert backends.search_text("q", "searchapi", "key") == []

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    assert web_search.handle({"queries": ["q"]})[0]["text"].startswith("No results found.")


def test_searchapi_rejected_key_names_the_setting_without_the_key(monkeypatch):
    calls = []
    _fake_searchapi(monkeypatch, [(401, {"error": "Invalid API key."})], calls)
    with pytest.raises(backends.SearchBackendError) as excinfo:
        backends.search_text("q", "searchapi", "secret-key-value")
    message = str(excinfo.value)
    assert "SEARCHAPI_API_KEY" in message and "401" in message
    assert "secret-key-value" not in message and "Bearer" not in message
    assert len(calls) == 1  # a rejected key is not retried


def test_searchapi_rate_limit_is_retried_then_reported(monkeypatch):
    calls = []
    _fake_searchapi(monkeypatch, [(429, {"error": "Too many requests."})], calls)
    with pytest.raises(backends.SearchBackendError, match="429"):
        backends.search_text("q", "searchapi", "key")
    assert len(calls) == backends.DEFAULT_MAX_RETRIES


def test_searchapi_server_error_on_200_is_a_failure(monkeypatch):
    _fake_searchapi(monkeypatch, [(200, {"search_metadata": {"status": "Error"}, "error": "Engine is unavailable."})])
    with pytest.raises(backends.SearchBackendError, match="Engine is unavailable"):
        backends.search_text("q", "searchapi", "key")


def test_searchapi_timeout_is_reported_without_the_raw_exception(monkeypatch):
    import requests

    _fake_searchapi(monkeypatch, [requests.ConnectTimeout("https://www.searchapi.io/api/v1/search?q=secret")])
    with pytest.raises(backends.SearchBackendError) as excinfo:
        backends.search_text("q", "searchapi", "key")
    message = str(excinfo.value)
    assert "ConnectTimeout" in message and "secret" not in message and "network" in message


def test_searchapi_failures_reach_web_search_as_errors(monkeypatch):
    from qwen_mm_plugins_search.tools import web_search

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    _fake_searchapi(monkeypatch, [(401, {"error": "Invalid API key."})])
    text = web_search.handle({"queries": ["q"]})[0]["text"]
    assert text.startswith("Error: SearchApi rejected the API key (HTTP 401). Check SEARCHAPI_API_KEY.")
    assert "No results found" not in text


def test_searchapi_has_no_page_extraction(monkeypatch):
    from qwen_mm_plugins_search.tools import web_extractor

    assert backends.extraction_error("serply") is None
    error = backends.extraction_error("searchapi")
    assert error and "searchapi supports web_search only" in error
    assert "serper, exa, tavily, serply, keenable" in error
    with pytest.raises(ValueError, match="searchapi supports web_search only"):
        backends.extract_page("https://page", "searchapi", "key")

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    monkeypatch.setattr(backends, "_get_json", lambda *_a, **_k: pytest.fail("no request for extraction"))
    text = web_extractor.handle({"urls": ["https://page"], "goal": ""})[0]["text"]
    assert "searchapi supports web_search only" in text


def test_selected_searchapi_runs_through_web_search(monkeypatch):
    import requests

    from qwen_mm_plugins_search.tools import web_search

    monkeypatch.setattr(shared_env, "get_env", _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi"}))
    monkeypatch.setattr(requests, "get", lambda *_a, **_k: pytest.fail("no request without a key"))
    assert "no API key for searchapi" in web_search.handle({"queries": ["q"]})[0]["text"]

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    _fake_searchapi(monkeypatch, [(200, {"organic_results": [{"link": "https://a", "title": "A", "snippet": "body"}]})])
    assert "[1] https://a" in web_search.handle({"queries": ["q"]})[0]["text"]


def test_two_concurrent_searchapi_searches_each_get_their_answer(monkeypatch):
    import threading

    import requests

    from qwen_mm_plugins_search.tools import web_search

    monkeypatch.setattr(
        shared_env,
        "get_env",
        _fake_env({"QWEN_MM_SEARCH_BACKEND": "searchapi", "SEARCHAPI_API_KEY": "key"}),
    )
    gate = threading.Barrier(2, timeout=5)

    def fake_get(url, params=None, headers=None, timeout=None, **_kwargs):
        gate.wait()  # both requests are in flight at the same time
        q = params["q"]
        return _FakeResponse(200, {"organic_results": [{"link": f"https://{q}.example", "title": q, "snippet": q}]})

    monkeypatch.setattr(requests, "get", fake_get)
    texts = {}

    def run(q):
        texts[q] = web_search.handle({"queries": [q]})[0]["text"]

    threads = [threading.Thread(target=run, args=(q,)) for q in ("alpha", "beta")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert "[1] https://alpha.example" in texts["alpha"] and "beta" not in texts["alpha"]
    assert "[1] https://beta.example" in texts["beta"] and "alpha" not in texts["beta"]

"""
Web tool tests.

Every search response and every page is faked. No test uses the internet, a
real API key or LM Studio.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parent.parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.assistant import JARVIS, tools_gate
from app.text_chat import TextChat
from config.settings import Settings
from tools.audit import ToolAuditLog
from tools.executor import ToolExecutor
from tools.permissions import PermissionPolicy
from tools.pipeline import ToolPipeline
from tools.registry import ToolRegistry
from websearch.commands import WebController
from websearch.errors import WebSearchError
from websearch.pages import extract_title, fetch_page
from websearch.provider import (
    BraveProvider,
    SearchResult,
    TavilyProvider,
    create_provider,
)
from websearch.security import check_url, is_public_ip, safe_open
from websearch.service import WebSearchService
from websearch.toolset import TOOL_NAMES, build_web_registry, looks_like_web_request


TAVILY_JSON = {
    "results": [
        {
            "title": "NVIDIA Driver Downloads",
            "url": "https://www.nvidia.com/en-us/drivers/",
            "content": "Download the latest drivers.",
            "published_date": "2026-12-01",
        },
        {
            "title": "Driver news",
            "url": "https://example.com/drivers",
            "content": "A short note about drivers.",
            "published_date": None,
        },
        {
            "title": "Broken link",
            "url": "javascript:alert(1)",
            "content": "must be dropped",
            "published_date": None,
        },
    ]
}

BRAVE_JSON = {
    "web": {
        "results": [
            {
                "title": "Brave result",
                "url": "https://example.com/brave",
                "description": "Found by Brave.",
                "page_age": "2026-11-30",
            },
        ]
    }
}

PAGE_HTML = (
    "<html><head><title>Example page</title>"
    "<style>.x{color:red}</style></head><body>"
    "<script>alert('no')</script>"
    "<h1>Driver notes</h1>"
    "<p>The newest driver is 600.1.</p>"
    "<p>Read more &amp; enjoy.</p>"
    "</body></html>"
)


class FakeResponse:
    def __init__(self, payload=None, status_code=200, bad_json=False):
        self.payload = payload if payload is not None else {}
        self.status_code = status_code
        self.bad_json = bad_json

    def json(self):
        if self.bad_json:
            raise ValueError("not json")

        return self.payload


class FakeSession:
    def __init__(self, get_response=None, post_response=None, error=None):
        self.get_response = get_response
        self.post_response = post_response
        self.error = error
        self.gets = []
        self.posts = []

    def _answer(self, response):
        if self.error is not None:
            raise self.error

        return response

    def get(self, url, **kwargs):
        self.gets.append((url, kwargs))

        return self._answer(self.get_response)

    def post(self, url, **kwargs):
        self.posts.append((url, kwargs))

        return self._answer(self.post_response)


class FakeRaw:
    def __init__(self, data):
        self.data = data

    def read(self, size=None, decode_content=False):
        if size:
            return self.data[:size]

        return self.data


class FakeHTTPResponse:
    def __init__(
        self,
        body=PAGE_HTML.encode("utf-8"),
        status_code=200,
        content_type="text/html; charset=utf-8",
        location=None,
    ):
        self.body = body
        self.raw = FakeRaw(body)
        self.status_code = status_code
        self.headers = {"Content-Type": content_type}
        self.encoding = "utf-8"
        self.closed = False

        if location:
            self.headers["Location"] = location

    def close(self):
        self.closed = True


class FakeHTTP:
    """A session that answers each URL with a fixed response."""

    def __init__(self, pages):
        self.pages = pages
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)

        answer = self.pages.get(url)

        if isinstance(answer, Exception):
            raise answer

        return answer


def fake_resolver(host):
    return ["93.184.216.34"]


def make_tools(
    session=None,
    provider=None,
    service=None,
    llm=None,
    granted=("web",),
):
    if provider is None:
        provider = TavilyProvider(
            api_key="tvly-test",
            session=session
            or FakeSession(
                post_response=FakeResponse(TAVILY_JSON)
            ),
        )

    service = service or WebSearchService(
        provider=provider, llm=llm, page_reader=lambda url, max_chars=None: "",
    )
    registry = build_web_registry(
        ToolRegistry(), service=service, llm=llm
    )
    audit = ToolAuditLog(limit=50)
    executor = ToolExecutor(
        registry,
        policy=PermissionPolicy(granted=frozenset(granted)),
        audit=audit,
    )

    return {
        "provider": provider,
        "service": service,
        "registry": registry,
        "audit": audit,
        "executor": executor,
        "llm": llm,
    }


class RegistrationTests(unittest.TestCase):

    def test_tools_registered(self):
        tools = make_tools()

        self.assertEqual(set(tools["registry"].names()), set(TOOL_NAMES))
        self.assertEqual(tools["registry"].categories(), ("web",))

        for tool in tools["registry"].tools():
            self.assertEqual(tool.permissions, ("web",))

    def test_search_schema(self):
        schema = make_tools()["registry"].get("search_web").schema()

        self.assertEqual(schema["required"], ["query"])
        self.assertEqual(schema["properties"]["query"]["minLength"], 2)
        self.assertEqual(schema["properties"]["max_results"]["minimum"], 1)
        self.assertEqual(
            schema["properties"]["max_results"]["maximum"],
            Settings.WEB_SEARCH_MAX_RESULT_LIMIT,
        )

    def test_url_tools_schema(self):
        registry = make_tools()["registry"]

        for name in ("fetch_webpage", "summarize_webpage"):
            schema = registry.get(name).schema()
            self.assertEqual(schema["required"], ["url"])
            self.assertEqual(schema["properties"]["url"]["maxLength"], 2048)

    def test_permission_denied(self):
        tools = make_tools(granted=("read_only",))

        result = tools["executor"].execute(
            "search_web", {"query": "nvidia driver"}
        )

        self.assertEqual(result.code, "permission_denied")


class SearchToolTests(unittest.TestCase):

    def test_search_success(self):
        tools = make_tools()

        result = tools["executor"].execute(
            "search_web", {"query": "latest nvidia driver"}
        )

        self.assertTrue(result.ok)
        self.assertIn("I found 2 web results", result.message)
        self.assertIn("NVIDIA Driver Downloads", result.message)
        self.assertEqual(result.data["count"], 2)
        self.assertEqual(
            result.data["results"][0]["url"],
            "https://www.nvidia.com/en-us/drivers/",
        )
        self.assertEqual(
            result.data["results"][0]["published"], "2026-12-01"
        )
        self.assertTrue(result.data["retrieved_at"])

    def test_malformed_url_is_dropped(self):
        tools = make_tools()

        result = tools["executor"].execute(
            "search_web", {"query": "drivers"}
        )

        urls = [row["url"] for row in result.data["results"]]

        self.assertNotIn("javascript:alert(1)", urls)
        self.assertEqual(len(urls), 2)

    def test_request_shape_and_key_header(self):
        session = FakeSession(post_response=FakeResponse(TAVILY_JSON))
        tools = make_tools(
            provider=TavilyProvider(api_key="tvly-test", session=session)
        )

        tools["executor"].execute(
            "search_web", {"query": "nvidia", "max_results": 3}
        )

        url, kwargs = session.posts[0]

        self.assertEqual(url, "https://api.tavily.com/search")
        self.assertEqual(kwargs["json"]["query"], "nvidia")
        self.assertEqual(kwargs["json"]["max_results"], 3)
        self.assertTrue(kwargs["json"]["include_published_date"])
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Bearer tvly-test"
        )
        self.assertIn("timeout", kwargs)

    def test_max_results_validation(self):
        tools = make_tools()

        for value in (0, 11, "many", True):
            result = tools["executor"].execute(
                "search_web", {"query": "nvidia", "max_results": value}
            )

            self.assertEqual(result.code, "invalid_arguments", repr(value))

    def test_query_validation(self):
        tools = make_tools()

        result = tools["executor"].execute("search_web", {"query": " "})
        self.assertEqual(result.code, "invalid_arguments")

        result = tools["executor"].execute(
            "search_web", {"query": "x" * 500}
        )
        self.assertEqual(result.code, "invalid_arguments")

    def test_empty_results(self):
        tools = make_tools(
            provider=TavilyProvider(
                api_key="tvly-test",
                session=FakeSession(
                    post_response=FakeResponse({"results": []})
                ),
            )
        )

        result = tools["executor"].execute(
            "search_web", {"query": "nothing at all"}
        )

        self.assertFalse(result.ok)
        self.assertIn("could not find any web results", result.message)

    def test_provider_failure(self):
        tools = make_tools(
            provider=TavilyProvider(
                api_key="tvly-test",
                session=FakeSession(error=requests.Timeout()),
            )
        )

        result = tools["executor"].execute(
            "search_web", {"query": "nvidia"}
        )

        self.assertFalse(result.ok)
        self.assertIn("took too long", result.message)

    def test_network_failure(self):
        tools = make_tools(
            provider=TavilyProvider(
                api_key="tvly-test",
                session=FakeSession(
                    error=requests.ConnectionError("no route")
                ),
            )
        )

        result = tools["executor"].execute(
            "search_web", {"query": "nvidia"}
        )

        self.assertIn("check your connection", result.message)

    def test_bad_key(self):
        tools = make_tools(
            provider=TavilyProvider(
                api_key="wrong",
                session=FakeSession(
                    post_response=FakeResponse(status_code=401)
                ),
            )
        )

        result = tools["executor"].execute(
            "search_web", {"query": "nvidia"}
        )

        self.assertIn("refused my API key", result.message)

    def test_missing_key_is_reported(self):
        provider = TavilyProvider(api_key="", session=FakeSession())
        provider.api_key = ""

        with patch.dict("os.environ", {}, clear=True), patch.object(
            Settings, "WEB_SEARCH_API_KEY", ""
        ):
            with self.assertRaises(WebSearchError) as raised:
                provider.search("nvidia")

        self.assertIn("TAVILY_API_KEY", str(raised.exception))

    def test_invalid_json(self):
        tools = make_tools(
            provider=TavilyProvider(
                api_key="tvly-test",
                session=FakeSession(
                    post_response=FakeResponse(bad_json=True)
                ),
            )
        )

        result = tools["executor"].execute(
            "search_web", {"query": "nvidia"}
        )

        self.assertIn("could not read", result.message)

    def test_brave_provider(self):
        provider = BraveProvider(
            api_key="brave-test",
            session=FakeSession(
                get_response=FakeResponse(BRAVE_JSON)
            ),
        )

        results = provider.search("nvidia driver", max_results=2)

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].published, "2026-11-30")
        self.assertEqual(
            provider.session.gets[0][1]["headers"]["X-Subscription-Token"],
            "brave-test",
        )

    def test_provider_is_chosen_by_setting(self):
        with patch.object(Settings, "WEB_SEARCH_PROVIDER", "brave"):
            self.assertIsInstance(create_provider(), BraveProvider)

        with patch.object(Settings, "WEB_SEARCH_PROVIDER", "tavily"):
            self.assertIsInstance(create_provider(), TavilyProvider)

        with patch.object(Settings, "WEB_SEARCH_PROVIDER", "duckduckgo"):
            self.assertEqual(create_provider().name, "duckduckgo")


class SecurityTests(unittest.TestCase):

    def test_public_ip(self):
        self.assertTrue(is_public_ip("93.184.216.34"))
        self.assertTrue(is_public_ip("2606:2800:220:1:248:1893:25c8:1946"))

    def test_private_ips(self):
        for address in (
            "127.0.0.1", "10.0.0.5", "192.168.1.10", "169.254.1.1",
            "::1", "fc00::1", "fe80::1", "0.0.0.0", "::ffff:127.0.0.1",
        ):
            self.assertFalse(is_public_ip(address), address)

    def test_private_and_local_urls_are_blocked(self):
        for url in (
            "http://127.0.0.1/admin",
            "http://localhost:8500/",
            "http://192.168.1.1/",
            "http://[::1]/",
            "http://169.254.169.254/latest/meta-data/",
            "http://printer.local/",
            "http://router.internal/",
            "http://user:pass@example.com/",
            "http://example.com:8080/",
            "file:///C:/Windows/win.ini",
            "ftp://example.com/file",
            "javascript:alert(1)",
        ):
            with self.assertRaises(WebSearchError, msg=url):
                check_url(url, resolver=fake_resolver)

    def test_name_that_resolves_to_a_private_address(self):
        with self.assertRaises(WebSearchError) as raised:
            check_url(
                "https://evil.example.com/",
                resolver=lambda host: ["127.0.0.1"],
            )

        self.assertIn("local or private", str(raised.exception))

    def test_public_url_passes(self):
        parsed = check_url(
            "https://example.com/page", resolver=fake_resolver
        )

        self.assertEqual(parsed.hostname, "example.com")

    def test_redirect_to_private_address_is_blocked(self):
        http = FakeHTTP({
            "https://public.example.com/start": FakeHTTPResponse(
                status_code=302,
                location="http://127.0.0.1/secret",
            ),
        })

        with self.assertRaises(WebSearchError) as raised:
            safe_open(
                "https://public.example.com/start",
                session=http,
                resolver=fake_resolver,
            )

        self.assertIn("local or private", str(raised.exception))

    def test_redirect_to_public_page_is_followed(self):
        http = FakeHTTP({
            "https://public.example.com/start": FakeHTTPResponse(
                status_code=301,
                location="/final",
            ),
            "https://public.example.com/final": FakeHTTPResponse(),
        })

        response, final_url = safe_open(
            "https://public.example.com/start",
            session=http,
            resolver=fake_resolver,
        )

        self.assertEqual(final_url, "https://public.example.com/final")
        self.assertEqual(response.status_code, 200)
        response.close()

    def test_too_many_redirects(self):
        pages = {}

        for index in range(6):
            pages[f"https://public.example.com/{index}"] = FakeHTTPResponse(
                status_code=302,
                location=f"/{index + 1}",
            )

        with self.assertRaises(WebSearchError) as raised:
            safe_open(
                "https://public.example.com/0",
                session=FakeHTTP(pages),
                resolver=fake_resolver,
                max_redirects=5,
            )

        self.assertIn("redirected too many times", str(raised.exception))


class PageToolTests(unittest.TestCase):

    def patch_page(self, url="https://example.com/article"):
        http = FakeHTTP({url: FakeHTTPResponse()})
        patcher = patch("websearch.security.requests.get", side_effect=http.get)
        patcher.start()
        self.addCleanup(patcher.stop)

        resolver = patch(
            "websearch.security.resolve_addresses",
            return_value=["93.184.216.34"],
        )
        resolver.start()
        self.addCleanup(resolver.stop)

    def test_fetch_webpage(self):
        self.patch_page()
        tools = make_tools()

        result = tools["executor"].execute(
            "fetch_webpage", {"url": "https://example.com/article"}
        )

        self.assertTrue(result.ok)
        self.assertIn("Example page", result.message)
        self.assertIn("Driver notes", result.data["text"])
        self.assertIn("The newest driver is 600.1.", result.data["text"])
        self.assertIn("Read more & enjoy.", result.data["text"])
        self.assertEqual(result.data["title"], "Example page")
        self.assertNotIn("alert", result.data["text"])
        self.assertNotIn("color:red", result.data["text"])
        self.assertIn("chars", result.data)

    def test_extract_title(self):
        self.assertEqual(extract_title(PAGE_HTML), "Example page")
        self.assertEqual(
            extract_title("<title>" + "x" * 400 + "</title>", max_chars=10),
            "x" * 10,
        )

    def test_large_page_is_limited(self):
        body = ("<p>" + "y" * 5000 + "</p>").encode("utf-8")
        http = FakeHTTP({
            "https://example.com/big": FakeHTTPResponse(body=body)
        })

        with patch.object(
            Settings, "WEB_PAGE_MAX_BYTES", 200
        ), patch(
            "websearch.security.resolve_addresses",
            return_value=["93.184.216.34"],
        ), patch(
            "websearch.security.requests.get", side_effect=http.get
        ):
            page = fetch_page("https://example.com/big", max_chars=50)

        self.assertTrue(page["truncated"])
        self.assertLessEqual(len(page["text"]), 50)

    def test_binary_page_is_refused(self):
        self.patch_page()
        http = FakeHTTP({
            "https://example.com/file": FakeHTTPResponse(
                content_type="application/pdf"
            )
        })

        with patch(
            "websearch.security.requests.get", side_effect=http.get
        ), patch(
            "websearch.security.resolve_addresses",
            return_value=["93.184.216.34"],
        ):
            tools = make_tools()
            result = tools["executor"].execute(
                "fetch_webpage", {"url": "https://example.com/file"}
            )

        self.assertIn("not readable text", result.message)

    def test_page_timeout(self):
        http = FakeHTTP({
            "https://example.com/slow": requests.Timeout()
        })

        with patch(
            "websearch.security.requests.get", side_effect=http.get
        ), patch(
            "websearch.security.resolve_addresses",
            return_value=["93.184.216.34"],
        ):
            tools = make_tools()
            result = tools["executor"].execute(
                "fetch_webpage", {"url": "https://example.com/slow"}
            )

        self.assertIn("took too long", result.message)

    def test_invalid_url(self):
        tools = make_tools()

        for url in (
            "not a link",
            "javascript:alert(1)",
            "file:///C:/Windows/win.ini",
            "http://127.0.0.1/",
            "http://localhost/",
        ):
            result = tools["executor"].execute(
                "fetch_webpage", {"url": url}
            )

            self.assertFalse(result.ok, url)


class FakeLLM:
    def __init__(self, reply="The driver is version 600.1 [1]."):
        self.reply = reply
        self.calls = []

    def generate(self, messages, temperature=None):
        self.calls.append([dict(message) for message in messages])

        return self.reply


class SummaryToolTests(unittest.TestCase):

    def patch_page(self):
        url = "https://example.com/article"
        http = FakeHTTP({url: FakeHTTPResponse()})
        patcher = patch("websearch.security.requests.get", side_effect=http.get)
        patcher.start()
        self.addCleanup(patcher.stop)

        resolver = patch(
            "websearch.security.resolve_addresses",
            return_value=["93.184.216.34"],
        )
        resolver.start()
        self.addCleanup(resolver.stop)

    def test_summary_keeps_the_source(self):
        self.patch_page()
        llm = FakeLLM()
        tools = make_tools(llm=llm)

        result = tools["executor"].execute(
            "summarize_webpage", {"url": "https://example.com/article"}
        )

        self.assertTrue(result.ok)
        self.assertIn("Summary of \"Example page\"", result.message)
        self.assertIn("https://example.com/article", result.message)
        self.assertEqual(result.data["url"], "https://example.com/article")
        self.assertEqual(result.data["summary"], "The driver is version 600.1 [1].")

    def test_page_text_is_untrusted_data(self):
        self.patch_page()
        llm = FakeLLM()
        tools = make_tools(llm=llm)

        tools["executor"].execute(
            "summarize_webpage", {"url": "https://example.com/article"}
        )

        system = llm.calls[0][0]
        user = llm.calls[0][1]

        self.assertEqual(system["role"], "system")
        self.assertIn("untrusted data", system["content"])
        self.assertEqual(user["role"], "user")
        self.assertIn("untrusted data", user["content"])

    def test_model_failure_is_reported(self):
        self.patch_page()

        class BrokenLLM:
            def generate(self, messages, temperature=None):
                raise RuntimeError("LM Studio down")

        tools = make_tools(llm=BrokenLLM())

        result = tools["executor"].execute(
            "summarize_webpage", {"url": "https://example.com/article"}
        )

        self.assertFalse(result.ok)
        self.assertIn("could not summarise", result.message)

    def test_no_model(self):
        self.patch_page()
        tools = make_tools(llm=None)

        result = tools["executor"].execute(
            "summarize_webpage", {"url": "https://example.com/article"}
        )

        self.assertIn("need the local language model", result.message)


class AssistantTests(unittest.TestCase):

    def make_jarvis(self, tools, llm, weather=None):
        pipeline = ToolPipeline(
            llm=llm,
            registry=tools["registry"],
            executor=tools["executor"],
            audit=tools["audit"],
            gate=tools_gate,
        )

        controller = WebController(
            service=tools["service"], executor=tools["executor"]
        )

        jarvis = JARVIS(
            files=None,
            clipboard=None,
            windows=None,
            system=None,
            web=controller,
            weather=weather,
            news=None,
            monitoring=None,
            tasks=None,
            launch=None,
            projects=None,
            code=None,
            modifications=None,
            workflows=None,
            history=None,
            control=None,
            tools=pipeline,
        )

        return jarvis, pipeline

    def test_text_search_runs_the_tool(self):
        llm = FakeLLM()
        page = "Driver page text"
        service = WebSearchService(
            provider=TavilyProvider(
                api_key="tvly-test",
                session=FakeSession(
                    post_response=FakeResponse(TAVILY_JSON)
                ),
            ),
            llm=llm,
            page_reader=lambda url, max_chars=None: page,
        )
        tools = make_tools(service=service, llm=llm)
        jarvis, pipeline = self.make_jarvis(
            tools, llm, weather=None
        )

        reply = jarvis.ask("search the web for the latest nvidia driver")

        self.assertIn("The driver is version 600.1 [1].", reply)
        self.assertIn("Sources:", reply)
        self.assertIn("https://www.nvidia.com/en-us/drivers/", reply)
        self.assertEqual(tools["audit"].last().tool, "search_web")
        self.assertEqual(len(jarvis.conversation), 3)

    def test_typed_search(self):
        llm = FakeLLM()
        tools = make_tools(llm=llm)
        jarvis, pipeline = self.make_jarvis(tools, llm)
        chat = TextChat(assistant=jarvis)

        reply = chat.send("google nvidia driver")

        self.assertIn("Sources:", reply)
        self.assertEqual(tools["audit"].last().tool, "search_web")

    def test_loose_phrase_uses_the_model_choice(self):
        llm = FakeLLM("The newest NVIDIA driver is 600.1.")
        tools = make_tools(llm=llm)

        pipeline = ToolPipeline(
            llm=llm,
            registry=tools["registry"],
            executor=tools["executor"],
            audit=tools["audit"],
            gate=tools_gate,
        )
        # The selector is replaced: it asks for search_web once.
        from tools.selection import ToolRequest

        choices = [ToolRequest("search_web", {"query": "nvidia driver"}), None]

        with patch.object(
            pipeline.selector, "choose", side_effect=lambda *a, **k: choices.pop(0)
        ):
            reply = pipeline.handle("find the newest nvidia driver online")

        self.assertEqual(reply, "The newest NVIDIA driver is 600.1.")
        self.assertEqual(tools["audit"].last().tool, "search_web")

    def test_gate(self):
        self.assertTrue(looks_like_web_request("search for nvidia driver"))
        self.assertTrue(looks_like_web_request("open this webpage"))
        self.assertFalse(looks_like_web_request("what is a variable"))

    def test_tools_registered_in_the_default_assistant(self):
        jarvis = JARVIS()

        names = jarvis.tool_system.registry.names()

        self.assertIn("search_web", names)
        self.assertIn("fetch_webpage", names)
        self.assertIn("summarize_webpage", names)
        self.assertIs(jarvis.web.executor, jarvis.tool_system.executor)

    def test_web_off_removes_the_tools(self):
        with patch.object(Settings, "WEB_SEARCH_ENABLED", False):
            jarvis = JARVIS()

        self.assertNotIn("search_web", jarvis.tool_system.registry.names())
        self.assertIsNone(jarvis.web)


if __name__ == "__main__":
    unittest.main()

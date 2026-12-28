import pytest

from brain.jarvis.validator import ValidationError, validate_call


CONFIG = {
    "apps": {"allowed": ["brave", "notepad"]},
    "folders": {"downloads": "/tmp"},
}


def test_youtube_search_accepts_query_only():
    assert validate_call("youtube_search", {"query": "hindi songs"}, CONFIG) == {
        "query": "hindi songs"
    }


def test_youtube_search_rejects_model_url():
    with pytest.raises(ValidationError):
        validate_call(
            "youtube_search",
            {"url": "https://www.youtube.com/results?search_query=x"},
            CONFIG,
        )


def test_search_query_rejects_url():
    with pytest.raises(ValidationError):
        validate_call(
            "youtube_search",
            {"query": "https://www.youtube.com/watch?v=1"},
            CONFIG,
        )


def test_open_url_rejects_file_scheme_and_backslash():
    with pytest.raises(ValidationError):
        validate_call("open_url", {"url": "file:///etc/passwd"}, CONFIG)
    with pytest.raises(ValidationError):
        validate_call("open_url", {"url": "C:\\Windows\\notepad.exe"}, CONFIG)


def test_unknown_tool_is_rejected():
    with pytest.raises(ValidationError):
        validate_call("delete", {}, CONFIG)


def test_wait_has_a_limit():
    assert validate_call("wait", {"seconds": 10}, CONFIG) == {"seconds": 10}
    with pytest.raises(ValidationError):
        validate_call("wait", {"seconds": 11}, CONFIG)

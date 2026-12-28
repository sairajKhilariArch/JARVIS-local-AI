from brain.jarvis.aliases import apply_aliases
from brain.jarvis.normalize import normalize


def test_barve_becomes_brave():
    value, applied = apply_aliases("open barve", {"barve": "brave"})
    assert value == "open brave"
    assert "barve->brave" in applied


def test_youtube_alias_and_filler():
    assert normalize("Hey JARVIS, can you please open utube") == "open utube"
    value, applied = apply_aliases("open utube", {"utube": "youtube"})
    assert value == "open youtube"
    assert applied

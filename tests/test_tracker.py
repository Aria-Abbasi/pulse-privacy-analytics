"""The tracker artifact must be fresh, tiny and cookieless."""

from __future__ import annotations

from pulse.tracker_build import ARTIFACT_PATH, SIZE_LIMIT, build, minify


def test_committed_artifact_matches_the_source() -> None:
    assert ARTIFACT_PATH.is_file()
    assert ARTIFACT_PATH.read_text(encoding="utf-8") == build()


def test_minified_tracker_is_under_the_budget() -> None:
    artifact = ARTIFACT_PATH.read_bytes()
    assert len(artifact) < SIZE_LIMIT
    assert len(artifact) < 2048
    assert b"\n" not in artifact


def test_tracker_never_uses_cookies_or_storage() -> None:
    artifact = ARTIFACT_PATH.read_text(encoding="utf-8")
    for forbidden in ("document.cookie", "localStorage", "sessionStorage", "indexedDB"):
        assert forbidden not in artifact


def test_tracker_uses_beacon_and_custom_events() -> None:
    artifact = ARTIFACT_PATH.read_text(encoding="utf-8")
    assert "sendBeacon" in artifact
    assert "data-site" in artifact
    assert "window.pulse" in artifact
    assert "utm_" in artifact


def test_minifier_preserves_strings_and_strips_comments() -> None:
    source = '/* banner */\nvar endpoint = "https://example.com/collect"; // trailing\n'
    result = minify(source)
    assert result == 'var endpoint="https://example.com/collect";'
    assert "/*" not in result


def test_minifier_keeps_required_separators() -> None:
    assert minify("var a = 1;\nvar b = a + a;\n") == "var a=1;var b=a+a;"
    assert minify("if (x) { y(); }") == "if(x){y();}"
    assert minify("a + +b") == "a+ +b"

"""User-agent classification used for bot filtering and coarse reporting.

Only coarse families are kept (never the raw user agent) so the analytics tables stay
free of device identifiers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_BOT_PATTERN = re.compile(
    r"bot|crawl|spider|slurp|headless|phantom|selenium|puppeteer|playwright|lighthouse"
    r"|pingdom|uptime|monitor|preview|prefetch|curl/|wget/|python-requests|python-urllib"
    r"|go-http-client|java/|okhttp|axios/|node-fetch|scrapy|feedfetcher|facebookexternalhit",
    re.IGNORECASE,
)

_BROWSER_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Edg/|EdgA/|EdgiOS/"), "edge"),
    (re.compile(r"OPR/|Opera"), "opera"),
    (re.compile(r"Firefox/|FxiOS/"), "firefox"),
    (re.compile(r"Chrome/|CriOS/"), "chrome"),
    (re.compile(r"Safari/"), "safari"),
)

_OS_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"Windows NT"), "windows"),
    (re.compile(r"Android"), "android"),
    (re.compile(r"iPhone|iPad|iPod"), "ios"),
    (re.compile(r"Mac OS X|Macintosh"), "macos"),
    (re.compile(r"Linux|X11"), "linux"),
)


@dataclass(frozen=True, slots=True)
class UserAgentInfo:
    browser: str
    os: str
    is_bot: bool


def is_bot(user_agent: str | None) -> bool:
    """A missing or blank user agent is treated as automated traffic."""
    if not user_agent or not user_agent.strip():
        return True
    return bool(_BOT_PATTERN.search(user_agent))


def browser_family(user_agent: str | None) -> str:
    ua = user_agent or ""
    for pattern, name in _BROWSER_RULES:
        if pattern.search(ua):
            return name
    return "other"


def os_family(user_agent: str | None) -> str:
    ua = user_agent or ""
    for pattern, name in _OS_RULES:
        if pattern.search(ua):
            return name
    return "other"


def classify(user_agent: str | None) -> UserAgentInfo:
    return UserAgentInfo(
        browser=browser_family(user_agent),
        os=os_family(user_agent),
        is_bot=is_bot(user_agent),
    )

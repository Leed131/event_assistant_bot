"""Websites for tests: every address the bot opens is one of `pages`, the others do not exist."""
import json

import httpx

REAL = httpx.AsyncClient


def open_only(monkeypatch, pages: dict[str, str]) -> list[str]:
    asked: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        page = pages.get(str(request.url).split("?")[0])
        return httpx.Response(200 if page is not None else 404, text=page or "", request=request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: REAL(transport=httpx.MockTransport(answer), **kw))
    return asked


def jsonld(*events: dict) -> str:
    return "".join(f'<script type="application/ld+json">{json.dumps({"@type": "Event", **event})}</script>' for event in events)

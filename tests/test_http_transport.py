import asyncio
import json
import time

import pytest
import requests.cookies

from cargr.config import Settings
from cargr.exceptions import CarGrBlockedError, CarGrUpstreamError
from cargr.http_transport import HttpTransport
from cargr.service import CarGrService, build_transport
from cargr.transport import BrowserTransport

CHALLENGE_HTML = "<html><head><title>Just a moment...</title></head></html>"
IP_BLOCK_HTML = "<html><title>Η διεύθυνση ip σου έχει αποκλειστεί</title></html>"
JSON_BODY = '{"status": 200, "data": {"ok": true}}'


class FakeResponse:
    def __init__(self, status: int, text: str, url: str = "https://www.car.gr/api/x"):
        self.status_code = status
        self.text = text
        self.url = url


class FakeSession:
    """Stands in for requests.Session; replays a scripted response list."""

    def __init__(self, responses: list[FakeResponse]):
        self._responses = list(responses)
        self.headers: dict = {}
        self.cookies = requests.cookies.RequestsCookieJar()
        self.calls: list[str] = []

    def get(self, url: str, timeout: float | None = None):  # noqa: ARG002 - signature parity
        self.calls.append(url)
        if len(self._responses) > 1:
            return self._responses.pop(0)
        return self._responses[0]

    def close(self) -> None:
        pass


class FakeWarmBrowser:
    alive = True

    def __init__(self, raw: dict | None = None):
        self.raw = raw or {"status": 200, "text": JSON_BODY, "url": "https://www.car.gr/api/x"}
        self.closed = False

    async def fetch(self, path: str) -> dict:  # noqa: ARG002 - signature parity
        return self.raw

    async def close(self) -> None:
        self.closed = True


def make_transport(monkeypatch, responses: list[FakeResponse], **settings_kwargs) -> tuple:
    import cargr.http_transport as ht

    fake = FakeSession(responses)
    monkeypatch.setattr(ht.requests, "Session", lambda: fake)
    settings = Settings(
        warm_on_startup=False,
        min_request_interval_s=0.0,
        retry_backoff_s=0.0,
        **settings_kwargs,
    )
    return HttpTransport(settings), fake


def install_warm_stub(monkeypatch, *, apply_ua: str = "UA-HARVESTED", browser=None) -> list:
    """Replace the browser warm-up with a stub that installs clearance cookies."""
    calls: list[dict] = []

    async def fake_warm(self):
        calls.append({"called": True})
        self._apply_session(
            [
                {
                    "name": "cf_clearance",
                    "value": "test-token",
                    "domain": ".car.gr",
                    "path": "/",
                    "expires": time.time() + 3600,
                    "secure": True,
                }
            ],
            apply_ua,
        )
        await self._persist_session()
        if browser is not None:
            self._warm_browser = browser

    monkeypatch.setattr(HttpTransport, "_ensure_warm_session", fake_warm)
    return calls


def test_fetch_json_returns_parsed_json(monkeypatch, tmp_path):
    transport, fake = make_transport(
        monkeypatch, [FakeResponse(200, JSON_BODY)], session_path=str(tmp_path / "s.json")
    )

    async def run():
        return await transport.fetch_json("/api/classifieds/search/results/?category=15001")

    response = asyncio.run(run())
    assert response.status == 200
    assert response.data == {"status": 200, "data": {"ok": True}}
    assert len(fake.calls) == 1


def test_challenge_triggers_warm_up_then_retry_succeeds(monkeypatch, tmp_path):
    transport, fake = make_transport(
        monkeypatch,
        [FakeResponse(403, CHALLENGE_HTML), FakeResponse(200, JSON_BODY)],
        session_path=str(tmp_path / "session.json"),
    )
    warm_calls = install_warm_stub(monkeypatch)

    response = asyncio.run(transport.fetch_json("/api/classifieds/59152373/"))
    assert response.data["data"] == {"ok": True}
    assert len(fake.calls) == 2
    assert len(warm_calls) == 1

    # The harvested session must be persisted for the next process.
    saved = json.loads((tmp_path / "session.json").read_text(encoding="utf-8"))
    assert saved["user_agent"] == "UA-HARVESTED"
    assert any(c["name"] == "cf_clearance" for c in saved["cookies"])


def test_browser_fallback_when_http_still_challenged(monkeypatch, tmp_path):
    transport, fake = make_transport(
        monkeypatch,
        [FakeResponse(403, CHALLENGE_HTML), FakeResponse(403, CHALLENGE_HTML)],
        session_path=str(tmp_path / "session.json"),
    )
    warm_browser = FakeWarmBrowser()
    install_warm_stub(monkeypatch, browser=warm_browser)

    response = asyncio.run(transport.fetch_json("/api/classifieds/59152373/"))
    assert response.data == {"status": 200, "data": {"ok": True}}
    # HTTP was retried once after warm-up, then the in-browser fetch ran.
    assert len(fake.calls) == 2
    assert warm_browser.closed is True


def test_ip_block_raises_without_warm_up(monkeypatch, tmp_path):
    transport, fake = make_transport(
        monkeypatch, [FakeResponse(403, IP_BLOCK_HTML)], session_path=str(tmp_path / "s.json")
    )
    warm_calls = install_warm_stub(monkeypatch)

    with pytest.raises(CarGrBlockedError) as excinfo:
        asyncio.run(transport.fetch_json("/api/classifieds/search/results/"))
    assert excinfo.value.blocked_ip is True
    assert warm_calls == []
    assert len(fake.calls) == 1


def test_persistent_rate_limit_gives_up(monkeypatch, tmp_path):
    transport, fake = make_transport(
        monkeypatch,
        [FakeResponse(429, "slow down")],
        session_path=str(tmp_path / "s.json"),
        max_retries=1,
    )
    install_warm_stub(monkeypatch)

    with pytest.raises(CarGrUpstreamError, match="rate limited"):
        asyncio.run(transport.fetch_json("/api/classifieds/search/results/"))
    assert len(fake.calls) == 2  # initial attempt + one retry


def test_session_round_trip_between_processes(monkeypatch, tmp_path):
    session_path = str(tmp_path / "session.json")

    transport1, _ = make_transport(
        monkeypatch,
        [FakeResponse(403, CHALLENGE_HTML), FakeResponse(200, JSON_BODY)],
        session_path=session_path,
    )
    install_warm_stub(monkeypatch)

    asyncio.run(transport1.fetch_json("/api/classifieds/59152373/"))
    asyncio.run(transport1.close())

    # A brand-new transport (new process simulation) must load the identity.
    transport2, fake2 = make_transport(
        monkeypatch, [FakeResponse(200, JSON_BODY)], session_path=session_path
    )
    asyncio.run(transport2.start())
    assert transport2._user_agent == "UA-HARVESTED"
    assert "cf_clearance" in [c.name for c in transport2._session.cookies]
    assert fake2.headers["User-Agent"] == "UA-HARVESTED"

    # Client-hint headers are intentionally never sent.
    assert "sec-ch-ua" not in fake2.headers
    asyncio.run(transport2.close())


def test_expired_cookies_are_dropped_on_load(monkeypatch, tmp_path):
    session_path = tmp_path / "session.json"
    session_path.write_text(
        json.dumps(
            {
                "version": 1,
                "saved_at": time.time(),
                "user_agent": "UA-OLD",
                "cookies": [
                    {
                        "name": "cf_clearance",
                        "value": "expired",
                        "domain": ".car.gr",
                        "path": "/",
                        "expires": int(time.time()) - 100,
                        "secure": True,
                    },
                    {
                        "name": "ss",
                        "value": "alive",
                        "domain": ".car.gr",
                        "path": "/",
                        "expires": int(time.time()) + 10000,
                        "secure": False,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    transport, _ = make_transport(monkeypatch, [FakeResponse(200, JSON_BODY)], session_path=str(session_path))

    asyncio.run(transport.start())
    names = [c.name for c in transport._session.cookies]
    assert "cf_clearance" not in names
    assert "ss" in names
    assert transport._user_agent == "UA-OLD"
    asyncio.run(transport.close())


def test_service_selects_transport_by_settings():
    http_service = CarGrService(settings=Settings(warm_on_startup=False, transport="http"))
    assert isinstance(http_service.client.transport, HttpTransport)

    browser_service = CarGrService(settings=Settings(warm_on_startup=False, transport="browser"))
    assert isinstance(browser_service.client.transport, BrowserTransport)

    assert isinstance(build_transport(Settings(transport="http")), HttpTransport)
    assert isinstance(build_transport(Settings(transport="browser")), BrowserTransport)


def test_invalid_transport_env_value(monkeypatch):
    from cargr.config import Settings as Cfg

    monkeypatch.setenv("CARGR_TRANSPORT", "telepathy")
    with pytest.raises(ValueError, match="CARGR_TRANSPORT"):
        Cfg.from_env()

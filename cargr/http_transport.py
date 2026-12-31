"""Plain-HTTP transport for car.gr's internal JSON API.

Talks HTTP at rest with a locally persisted session, so no browser runs in
the steady state. If car.gr challenges a request, a short-lived headless
Chrome run refreshes the session and the request is retried; as a last
resort it executes as a same-origin ``fetch()`` inside that browser before
it closes (parity with :class:`cargr.transport.BrowserTransport`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import requests

from .config import Settings
from .exceptions import CarGrBlockedError, CarGrTransportError, CarGrUpstreamError
from .transport import (
    _CHALLENGE_MARKERS,
    _FETCH_JS,
    _IP_BLOCK_MARKERS,
    JsonResponse,
    classify_non_json_response,
)

logger = logging.getLogger(__name__)

# Identity used until a session is harvested; the browser-derived UA replaces
# it. Deliberately no client-hint (sec-ch-ua) headers: car.gr rejects guessed
# brand lists with its own error page.
_FALLBACK_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

_SESSION_VERSION = 1


class HttpTransport:
    """Serialised async transport that uses plain HTTP with on-demand warm-up."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.base_url.rstrip("/")
        self._session: requests.Session | None = None
        self._user_agent = _FALLBACK_USER_AGENT
        self._warm_browser: _WarmBrowser | None = None
        self._started = False
        self._start_lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._last_request_at = 0.0

    # ------------------------------------------------------------------
    # Session file
    # ------------------------------------------------------------------
    @property
    def session_path(self) -> Path:
        if self.settings.session_path:
            return Path(self.settings.session_path).expanduser()
        return Path.home() / ".cargr" / "session.json"

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        if self._started:
            return
        async with self._start_lock:
            if self._started:
                return
            session = requests.Session()
            self._session = session
            self._apply_default_headers()
            loaded = await asyncio.to_thread(self._load_session)
            self._started = True
            logger.info(
                "HTTP transport started (session_file=%s, cookies=%d, warm_headless=%s)",
                self.session_path,
                len(session.cookies),
                self.settings.warm_headless,
            )
            if loaded:
                logger.info("Loaded persisted clearance session from %s", self.session_path)

    async def close(self) -> None:
        async with self._request_lock:
            await self._close_warm_browser()
            session = self._session
            self._session = None
            self._started = False
            if session is not None:
                try:
                    session.close()
                except Exception:  # pragma: no cover - best effort
                    pass

    # ------------------------------------------------------------------
    # Headers / cookies
    # ------------------------------------------------------------------
    def _apply_default_headers(self) -> None:
        assert self._session is not None
        self._session.headers.update(
            {
                "User-Agent": self._user_agent,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "el-GR,el;q=0.9,en;q=0.8",
                "Referer": f"{self.base_url}/classifieds/cars/",
                "Origin": self.base_url,
                "Sec-Fetch-Dest": "empty",
                "Sec-Fetch-Mode": "cors",
                "Sec-Fetch-Site": "same-origin",
            }
        )

    def _apply_session(self, cookies: list[dict], user_agent: str) -> None:
        """Adopt a harvested cookie set + User-Agent as the HTTP identity."""
        assert self._session is not None
        now = time.time()
        for cookie in cookies:
            expires = cookie.get("expires", -1)
            if expires and expires > 0 and expires < now:
                continue
            kwargs: dict[str, Any] = {
                "domain": cookie.get("domain"),
                "path": cookie.get("path") or "/",
            }
            if expires and expires > 0:
                kwargs["expires"] = int(expires)
            if cookie.get("secure"):
                kwargs["secure"] = True
            try:
                self._session.cookies.set(cookie["name"], cookie["value"], **kwargs)
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("Could not adopt cookie %s: %s", cookie.get("name"), exc)
        if user_agent:
            self._user_agent = user_agent
            self._session.headers["User-Agent"] = user_agent

    def _load_session(self) -> bool:
        path = self.session_path
        if not path.is_file():
            return False
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Ignoring unreadable session file %s: %s", path, exc)
            return False
        if not isinstance(payload, dict):
            return False
        user_agent = payload.get("user_agent")
        cookies = payload.get("cookies")
        if isinstance(user_agent, str) and user_agent:
            self._user_agent = user_agent
            assert self._session is not None
            self._session.headers["User-Agent"] = user_agent
        if isinstance(cookies, list):
            self._apply_session([c for c in cookies if isinstance(c, dict)], "")
        return True

    async def _persist_session(self) -> None:
        assert self._session is not None
        cookies = []
        for cookie in self._session.cookies:
            cookies.append(
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path or "/",
                    "expires": int(cookie.expires) if cookie.expires else -1,
                    "secure": bool(cookie.secure),
                }
            )
        payload = {
            "version": _SESSION_VERSION,
            "saved_at": time.time(),
            "user_agent": self._user_agent,
            "cookies": cookies,
        }
        path = self.session_path

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(path.parent), prefix=".session-", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(payload, handle, ensure_ascii=False)
                try:
                    os.chmod(tmp_name, 0o600)
                except OSError:  # pragma: no cover - platform dependent
                    pass
                os.replace(tmp_name, path)
            finally:
                if os.path.exists(tmp_name):
                    try:
                        os.unlink(tmp_name)
                    except OSError:  # pragma: no cover
                        pass

        await asyncio.to_thread(_write)
        logger.info("Persisted clearance session to %s (%d cookies)", path, len(cookies))

    # ------------------------------------------------------------------
    # Request flow
    # ------------------------------------------------------------------
    async def fetch_json(self, path: str) -> JsonResponse:
        """Fetch a same-origin path over HTTP, warming up clearance on demand."""
        if not path.startswith("/"):
            path = "/" + path
        await self.start()
        async with self._request_lock:
            await self._respect_rate_limit()
            retries = 0
            warmed = False
            try:
                for _attempt in range(self.settings.max_retries + 4):
                    kind, response, status = await self._http_attempt(path)
                    if kind == "ok":
                        return response  # type: ignore[return-value]
                    if kind == "challenge":
                        if not warmed:
                            warmed = True
                            try:
                                await self._ensure_warm_session()
                            except CarGrBlockedError as exc:
                                logger.warning("Clearance warm-up blocked: %s", exc)
                                raise
                            except Exception as exc:
                                logger.warning("Clearance warm-up failed: %s", exc)
                            continue
                        return await self._browser_fallback(path)
                    if kind == "blocked_ip":
                        raise CarGrBlockedError(
                            "car.gr blocked this IP/browser session. "
                            "Try again later from a different network or a normal Chrome session.",
                            blocked_ip=True,
                        )
                    if kind == "rate_limited":
                        retries += 1
                        if retries > self.settings.max_retries:
                            raise CarGrUpstreamError("car.gr rate limited the request (HTTP 429).")
                        await asyncio.sleep(self.settings.retry_backoff_s * retries)
                        continue
                    if kind == "server_error":
                        retries += 1
                        if retries > self.settings.max_retries:
                            raise CarGrUpstreamError(
                                f"car.gr returned HTTP {status} for {path}."
                            )
                        await asyncio.sleep(self.settings.retry_backoff_s)
                        continue
                    if kind == "transport_error":
                        retries += 1
                        if retries > self.settings.max_retries:
                            raise CarGrTransportError(f"Could not reach car.gr for {path}.")
                        await asyncio.sleep(self.settings.retry_backoff_s)
                        continue
                    raise CarGrUpstreamError(f"car.gr returned a non-JSON response for {path}.")
                raise CarGrUpstreamError(f"Failed to fetch {path} from car.gr.")
            finally:
                # The browser exists only to establish clearance for this call.
                await self._close_warm_browser()

    async def _respect_rate_limit(self) -> None:
        interval = max(0.0, self.settings.min_request_interval_s)
        elapsed = time.monotonic() - self._last_request_at
        if interval and elapsed < interval:
            await asyncio.sleep(interval - elapsed)
        self._last_request_at = time.monotonic()

    async def _http_attempt(self, path: str) -> tuple[str, JsonResponse | None, int]:
        assert self._session is not None
        url = self.base_url + path
        try:
            resp = await asyncio.to_thread(
                self._session.get, url, timeout=self.settings.http_timeout_s
            )
        except Exception as exc:
            logger.warning("HTTP request failed for %s: %s", path, exc)
            return "transport_error", None, 0

        text = resp.text or ""
        try:
            parsed = json.loads(text)
        except Exception:
            parsed = None
        if isinstance(parsed, (dict, list)):
            self._last_request_at = time.monotonic()
            return (
                "ok",
                JsonResponse(status=resp.status_code, data=parsed, url=str(resp.url)),
                resp.status_code,
            )

        kind = classify_non_json_response(resp.status_code, text)
        if kind == "invalid_json" and resp.status_code == 403:
            # car.gr's own error page: a fresh browser session is the way out.
            kind = "challenge"
        logger.warning(
            "Non-JSON response from %s: status=%s kind=%s", path, resp.status_code, kind
        )
        return kind, None, resp.status_code

    # ------------------------------------------------------------------
    # Warm-up (short-lived headless Chrome)
    # ------------------------------------------------------------------
    async def _ensure_warm_session(self) -> None:
        if self._warm_browser is not None and self._warm_browser.alive:
            return
        logger.info(
            "Clearance warm-up starting (headless=%s)", self.settings.warm_headless
        )
        browser = _WarmBrowser(self.settings)
        await browser.start()
        try:
            await browser.harvest(self.base_url)
        except Exception:
            await browser.close()
            raise
        self._apply_session(browser.cookies, browser.user_agent)
        await self._persist_session()
        self._warm_browser = browser
        logger.info(
            "Clearance warm-up complete (ua=%s, cookies=%d)",
            browser.user_agent,
            len(browser.cookies),
        )

    async def _close_warm_browser(self) -> None:
        browser = self._warm_browser
        self._warm_browser = None
        if browser is not None:
            await browser.close()

    async def _browser_fallback(self, path: str) -> JsonResponse:
        """Last resort: same-origin fetch inside the warm-up browser."""
        browser = self._warm_browser
        if browser is None or not browser.alive:
            raise CarGrTransportError(
                "car.gr issued a Cloudflare challenge and the browser warm-up "
                "is unavailable, so the request could not be completed."
            )
        raw = await browser.fetch(path)
        try:
            return interpret_browser_response(raw, path)
        except CarGrBlockedError as exc:
            logger.warning("In-browser fetch still blocked for %s: %s", path, exc)
            raise


def interpret_browser_response(raw: dict[str, Any], path: str) -> JsonResponse:
    """Turn a browser ``fetch()`` result into a JsonResponse or raise."""
    if raw.get("error"):
        raise CarGrTransportError(f"Browser fetch failed: {raw.get('error')}")
    status = int(raw.get("status") or 0)
    text = raw.get("text") or ""
    try:
        parsed = json.loads(text)
    except Exception:
        parsed = None
    if isinstance(parsed, (dict, list)):
        return JsonResponse(status=status, data=parsed, url=raw.get("url"))
    kind = classify_non_json_response(status, text)
    if kind == "challenge":
        raise CarGrBlockedError(
            "Cloudflare challenge did not clear even after a browser warm-up. "
            "Try again later or from a different network."
        )
    if kind == "blocked_ip":
        raise CarGrBlockedError(
            f"car.gr blocked this IP/browser session (HTTP {status}).",
            blocked_ip=True,
        )
    if kind == "rate_limited":
        raise CarGrUpstreamError("car.gr rate limited the request (HTTP 429).")
    if kind == "server_error":
        raise CarGrUpstreamError(f"car.gr returned HTTP {status} for {path}.")
    raise CarGrUpstreamError(
        f"car.gr returned a non-JSON response (HTTP {status}) for {path}."
    )


class _WarmBrowser:
    """Short-lived real Chrome used to refresh the local session on demand."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._pw: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._page: Any = None
        self.cookies: list[dict] = []
        self.user_agent = ""

    @property
    def alive(self) -> bool:
        try:
            return self._browser is not None and self._browser.is_connected()
        except Exception:  # pragma: no cover - defensive
            return False

    async def start(self) -> None:
        try:
            from playwright.async_api import async_playwright
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise CarGrTransportError(
                "Playwright is not installed. Install dependencies with 'uv sync' "
                "or 'pip install playwright'."
            ) from exc

        self._pw = await async_playwright().start()
        try:
            kwargs: dict[str, Any] = {}
            args = [
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
                f"--window-size={self.settings.viewport_width},{self.settings.viewport_height}",
            ]
            if self.settings.browser_no_sandbox:
                args.append("--no-sandbox")
            if self.settings.browser_disable_dev_shm:
                args.append("--disable-dev-shm-usage")
            if self.settings.browser_disable_crashpad:
                args.append("--disable-crashpad-for-testing")
            if self.settings.chrome_executable:
                kwargs["executable_path"] = self.settings.chrome_executable
            elif self.settings.browser_channel:
                kwargs["channel"] = self.settings.browser_channel

            try:
                self._browser = await self._pw.chromium.launch(
                    headless=self.settings.warm_headless, args=args, **kwargs
                )
            except Exception:
                if self.settings.chrome_executable or not self.settings.browser_channel:
                    raise
                # No such channel (e.g. container images with only Playwright's
                # bundled Chromium): retry with the default browser.
                logger.warning(
                    "Browser channel %r failed for warm-up; falling back to default Chromium",
                    self.settings.browser_channel,
                )
                kwargs.pop("channel", None)
                self._browser = await self._pw.chromium.launch(
                    headless=self.settings.warm_headless, args=args, **kwargs
                )

            # Derive the UA from the browser itself and drop the "Headless"
            # marker - car.gr rejects the stock headless UA.
            probe_context = (
                self._browser.contexts[0]
                if self._browser.contexts
                else await self._browser.new_context()
            )
            probe_page = (
                probe_context.pages[0] if probe_context.pages else await probe_context.new_page()
            )
            raw_ua = await probe_page.evaluate("() => navigator.userAgent")
            self.user_agent = str(raw_ua).replace("HeadlessChrome", "Chrome")

            self._context = await self._browser.new_context(
                user_agent=self.user_agent,
                locale=self.settings.locale,
                timezone_id=self.settings.timezone_id,
                viewport={
                    "width": self.settings.viewport_width,
                    "height": self.settings.viewport_height,
                },
            )
            self._page = await self._context.new_page()
        except Exception as exc:
            await self.close()
            if isinstance(exc, CarGrTransportError):
                raise
            raise CarGrTransportError(
                f"Could not start warm-up browser: {exc}. "
                "A real Chrome installation is required for clearance warm-up."
            ) from exc

    async def harvest(self, base_url: str) -> None:
        """Visit car.gr pages until a usable clearance cookie exists."""
        if self._page is None:
            raise CarGrTransportError("Warm-up browser page is not available")

        # Category page first (clears any pending challenge), then a real
        # listing page; its link is read from the category page so no listing
        # URL is hard-coded.
        await self._goto_and_wait(f"{base_url}/classifieds/cars/")

        listing_url = None
        try:
            listing_url = await self._page.evaluate(
                """() => {
                    const link = document.querySelector('a[href*="/view/"]');
                    return link ? link.href : null;
                }"""
            )
        except Exception as exc:
            logger.debug("Could not read a listing link from the category page: %s", exc)

        if listing_url:
            await self._goto_and_wait(str(listing_url))
            # Give the clearance cookie a moment to become usable for fetch().
            await asyncio.sleep(1.0)
        else:  # pragma: no cover - layout fallback
            logger.warning(
                "No listing link found on the category page; harvesting cookies anyway"
            )

        assert self._context is not None
        self.cookies = await self._context.cookies()

    async def fetch(self, path: str) -> dict[str, Any]:
        if self._page is None or self._page.is_closed():
            raise CarGrTransportError("Warm-up browser page is not available")
        return await self._page.evaluate(_FETCH_JS, path)

    async def _goto_and_wait(self, url: str) -> None:
        page = self._page
        try:
            await page.goto(
                url,
                wait_until="domcontentloaded",
                timeout=self.settings.navigation_timeout_ms,
            )
        except Exception as exc:
            logger.debug("Navigation to %s raised %s (will inspect page state)", url, exc)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.clearance_timeout_s
        challenge_seen = False
        while loop.time() < deadline:
            try:
                state = await page.evaluate(
                    """() => ({
                        title: document.title || '',
                        body: (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 1200),
                    })"""
                )
            except Exception:
                await asyncio.sleep(0.8)
                continue
            title = str(state.get("title") or "")
            body = str(state.get("body") or "")
            lowered = f"{title}\n{body}".lower()
            is_challenge = any(marker in lowered for marker in _CHALLENGE_MARKERS)
            if is_challenge and not challenge_seen:
                challenge_seen = True
                logger.info(
                    "Challenge page seen at %s; waiting up to %.0fs for it to clear",
                    url,
                    self.settings.clearance_timeout_s,
                )
            if not is_challenge and any(marker in lowered for marker in _IP_BLOCK_MARKERS):
                raise CarGrBlockedError(
                    "car.gr blocked this IP/browser session while loading a page.",
                    blocked_ip=True,
                )
            if not is_challenge and title:
                logger.info("Warm-up page settled: %s", title)
                return
            await asyncio.sleep(0.8)

        raise CarGrBlockedError(
            "Timed out waiting for the car.gr / Cloudflare challenge to clear "
            "during warm-up."
        )

    async def close(self) -> None:
        for obj_name in ("_page", "_context", "_browser"):
            obj = getattr(self, obj_name)
            setattr(self, obj_name, None)
            if obj is not None:
                try:
                    await obj.close()
                except Exception:  # pragma: no cover - best effort
                    pass
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:  # pragma: no cover - best effort
                pass
            self._pw = None

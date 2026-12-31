"""Browser-backed transport for car.gr's internal JSON API.

Direct HTTP clients (requests, curl_cffi, headless browsers) are commonly
blocked by car.gr / Cloudflare. A real, headed Chrome process using a fresh
temporary profile can load car.gr pages and execute same-origin fetches
against the site's internal JSON endpoints. The window is moved offscreen by
default so it does not interrupt the desktop while remaining a real headed
browser (headless browsers are much more likely to be challenged).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Settings
from .exceptions import CarGrBlockedError, CarGrTransportError, CarGrUpstreamError

logger = logging.getLogger(__name__)

_CHALLENGE_MARKERS = (
    "just a moment",
    "performing security verification",
    "πραγματοποιείται επαλήθευση",
    "περιμένετε...",
    "cf-chl",
    "challenge-platform",
    "cf_chl_opt",
    "enable javascript and cookies to continue",
)

_IP_BLOCK_MARKERS = (
    "η διεύθυνση ip σου έχει αποκλειστεί",
    "ip σου έχει αποκλειστεί",
    "your ip address has been blocked",
    "has been blocked",
    "error 1020",
    "access denied",
)

_KIOSK_PAGE = "<!doctype html><html><body><title>client bootstrap</title></body></html>"

_FETCH_JS = """async (path) => {
    try {
        const response = await fetch(path, {
            credentials: 'same-origin',
            headers: { 'Accept': 'application/json' },
        });
        const text = await response.text();
        return {
            status: response.status,
            contentType: response.headers.get('content-type') || '',
            text,
            url: response.url,
        };
    } catch (error) {
        return { error: String(error), status: 0, text: '', contentType: '' };
    }
}"""


@dataclass(frozen=True)
class JsonResponse:
    status: int
    data: Any
    url: str | None = None


def classify_non_json_response(status: int, text: str) -> str:
    """Classify a non-JSON response body.

    Returns one of: "blocked_ip", "challenge", "rate_limited", "server_error",
    "invalid_json".
    """
    lowered = (text or "").lower()
    # Cloudflare's challenge HTML can contain generic phrases such as
    # "access denied" / "has been blocked" in its scripts, so detect the
    # challenge page before treating the response as a terminal IP block.
    if any(marker in lowered for marker in _CHALLENGE_MARKERS):
        return "challenge"
    if any(marker in lowered for marker in _IP_BLOCK_MARKERS):
        return "blocked_ip"
    if status == 429:
        return "rate_limited"
    if status >= 500:
        return "server_error"
    return "invalid_json"


def find_chrome_executable(settings: Settings) -> str | None:
    """Locate an installed real Chrome/Chromium executable, if available."""
    if settings.chrome_executable:
        return settings.chrome_executable

    if settings.browser_channel not in (None, "chrome", "chromium"):
        return None

    candidates: list[str] = []
    if sys.platform == "win32":
        for env_name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            base = os.environ.get(env_name)
            if base:
                candidates.append(str(Path(base) / "Google/Chrome/Application/chrome.exe"))
                candidates.append(str(Path(base) / "Chromium/Application/chrome.exe"))
    elif sys.platform == "darwin":
        candidates.extend(
            [
                "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
            ]
        )
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser"):
            found = shutil.which(name)
            if found:
                candidates.append(found)

    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _debug_endpoint_ready(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=0.5) as response:
            return response.status == 200
    except Exception:
        return False


class BrowserTransport:
    """Serialised async browser transport with same-origin JSON fetch."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.base_url = settings.base_url.rstrip("/")
        self._pw = None
        self._browser = None
        self._context = None
        self._page = None
        self._chrome_process: subprocess.Popen | None = None
        self._profile_dir: str | None = None
        self._debug_port: int | None = None
        self._started = False
        self._start_lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._last_request_at = 0.0

    @property
    def started(self) -> bool:
        return self._started and self._page is not None and not self._page.is_closed()

    async def start(self) -> None:
        if self.started:
            return
        async with self._start_lock:
            if self.started:
                return
            try:
                from playwright.async_api import async_playwright
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise CarGrTransportError(
                    "Playwright is not installed. Install dependencies with 'uv sync' or 'pip install playwright'."
                ) from exc

            try:
                self._pw = await async_playwright().start()
                cdp_browser = None
                if not self.settings.headless or find_chrome_executable(self.settings):
                    try:
                        cdp_browser = await self._launch_cdp_chrome()
                    except Exception as exc:
                        if self.settings.chrome_executable:
                            raise
                        logger.warning(
                            "Real Chrome CDP launch failed (%s); falling back to Playwright launch", exc
                        )
                        await self._cleanup_chrome_process()

                if cdp_browser is not None:
                    self._browser = cdp_browser
                    self._context = (
                        cdp_browser.contexts[0] if cdp_browser.contexts else await cdp_browser.new_context()
                    )
                    self._page = (
                        self._context.pages[0] if self._context.pages else await self._context.new_page()
                    )
                else:
                    self._browser = await self._launch_playwright_browser()
                    self._context = await self._browser.new_context(
                        locale=self.settings.locale,
                        timezone_id=self.settings.timezone_id,
                        viewport={
                            "width": self.settings.viewport_width,
                            "height": self.settings.viewport_height,
                        },
                    )
                    self._page = await self._context.new_page()

                await self._load_bootstrap(self._page)
                self._started = True
                logger.info(
                    "Browser transport started (mode=%s, channel=%s, headless=%s)",
                    "cdp-real-chrome" if self._chrome_process is not None else "playwright",
                    self.settings.browser_channel,
                    self.settings.headless,
                )
            except Exception as exc:
                await self._cleanup()
                if isinstance(exc, CarGrTransportError):
                    raise
                raise CarGrTransportError(
                    f"Could not start browser transport: {exc}. "
                    "A real Chrome installation and a display are usually required "
                    "(headless browsers are commonly blocked by car.gr)."
                ) from exc

    async def _load_bootstrap(self, page) -> None:
        async def _placeholder(route):
            await route.fulfill(
                status=200,
                content_type="text/html; charset=utf-8",
                body=_KIOSK_PAGE,
            )

        await page.route(f"{self.base_url}/__client__", _placeholder)
        try:
            # Load a tiny same-origin document without asking car.gr's edge for
            # a full page. Same-origin fetch() can then call /api/...
            await page.goto(
                f"{self.base_url}/__client__",
                wait_until="domcontentloaded",
                timeout=self.settings.browser_timeout_ms,
            )
        except Exception as exc:
            logger.debug("Bootstrap page failed (%s); loading category page instead", exc)
            await page.goto(
                f"{self.base_url}/classifieds/cars/",
                wait_until="domcontentloaded",
                timeout=self.settings.navigation_timeout_ms,
            )

    async def _launch_cdp_chrome(self):
        """Launch a real Chrome process with remote debugging and connect over CDP."""
        executable = find_chrome_executable(self.settings)
        if not executable:
            return None
        if not Path(executable).is_file():
            raise CarGrTransportError(f"Chrome executable not found: {executable}")

        port = _find_free_port()
        profile_dir = tempfile.mkdtemp(prefix="cargr-chrome-")
        args = [
            executable,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
            f"--window-size={self.settings.viewport_width},{self.settings.viewport_height}",
        ]
        if self.settings.offscreen:
            args.append("--window-position=-32000,-32000")
        if self.settings.headless:
            args.append("--headless=new")
        if self.settings.browser_no_sandbox:
            args.append("--no-sandbox")
        if self.settings.browser_disable_dev_shm:
            args.append("--disable-dev-shm-usage")
        if self.settings.browser_disable_crashpad:
            args.append("--disable-crashpad-for-testing")
        args.append("about:blank")

        try:
            process = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            shutil.rmtree(profile_dir, ignore_errors=True)
            raise CarGrTransportError(f"Could not launch Chrome ({executable}): {exc}") from exc

        self._chrome_process = process
        self._profile_dir = profile_dir
        self._debug_port = port

        deadline = asyncio.get_running_loop().time() + 20.0
        while asyncio.get_running_loop().time() < deadline:
            if process.poll() is not None:
                await self._cleanup_chrome_process()
                raise CarGrTransportError(
                    f"Chrome exited during startup with code {process.returncode}."
                )
            if await asyncio.to_thread(_debug_endpoint_ready, port):
                break
            await asyncio.sleep(0.25)
        else:
            await self._cleanup_chrome_process()
            raise CarGrTransportError("Timed out waiting for Chrome remote debugging endpoint.")

        try:
            return await self._pw.chromium.connect_over_cdp(
                f"http://127.0.0.1:{port}", timeout=20_000
            )
        except Exception as exc:
            await self._cleanup_chrome_process()
            raise CarGrTransportError(f"Could not connect to Chrome over CDP: {exc}") from exc

    async def _launch_playwright_browser(self):
        args = ["--disable-blink-features=AutomationControlled"]
        if self.settings.browser_no_sandbox:
            args.append("--no-sandbox")
        if self.settings.browser_disable_dev_shm:
            args.append("--disable-dev-shm-usage")
        if self.settings.browser_disable_crashpad:
            args.append("--disable-crashpad-for-testing")
        kwargs: dict[str, Any] = {
            "headless": self.settings.headless,
            "args": args,
        }
        if self.settings.chrome_executable:
            kwargs["executable_path"] = self.settings.chrome_executable
        elif self.settings.browser_channel:
            kwargs["channel"] = self.settings.browser_channel

        try:
            return await self._pw.chromium.launch(**kwargs)
        except Exception as exc:
            if not self.settings.chrome_executable and self.settings.browser_channel:
                logger.warning(
                    "Browser channel %r failed to launch (%s); falling back to default Chromium",
                    self.settings.browser_channel,
                    exc,
                )
                kwargs.pop("channel", None)
                return await self._pw.chromium.launch(**kwargs)
            raise

    async def _cleanup_chrome_process(self) -> None:
        process = self._chrome_process
        self._chrome_process = None
        self._debug_port = None
        if process is not None:
            try:
                if process.poll() is None:
                    process.terminate()
                    try:
                        await asyncio.to_thread(process.wait, 3)
                    except subprocess.TimeoutExpired:
                        if sys.platform == "win32":
                            await asyncio.to_thread(
                                subprocess.run,
                                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                capture_output=True,
                            )
                        else:
                            process.kill()
            except Exception:
                logger.debug("Error while terminating Chrome process", exc_info=True)
        profile_dir = self._profile_dir
        self._profile_dir = None
        if profile_dir:
            await asyncio.sleep(0.2)
            shutil.rmtree(profile_dir, ignore_errors=True)

    async def _cleanup(self) -> None:
        self._started = False
        page = self._page
        self._page = None
        if page is not None:
            try:
                if not page.is_closed():
                    await page.close()
            except Exception:
                pass
        for obj_name in ("_context", "_browser"):
            obj = getattr(self, obj_name)
            setattr(self, obj_name, None)
            if obj is not None:
                try:
                    await obj.close()
                except Exception:
                    pass
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        await self._cleanup_chrome_process()

    async def close(self) -> None:
        async with self._request_lock:
            await self._cleanup()

    async def fetch_json(self, path: str) -> JsonResponse:
        """Fetch a same-origin path and return parsed JSON response."""
        if not path.startswith("/"):
            path = "/" + path
        await self.start()
        async with self._request_lock:
            await self._respect_rate_limit()
            last_error: Exception | None = None
            challenge_recoveries = 0
            retries = 0
            for _attempt in range(self.settings.max_retries + 2):
                try:
                    raw = await self._evaluate_fetch(path)
                except Exception as exc:
                    last_error = exc
                    logger.warning("Browser fetch failed for %s: %s", path, exc)
                    challenge_recoveries += 1
                    if challenge_recoveries > self.settings.max_retries + 1:
                        raise CarGrTransportError(f"Browser fetch failed: {exc}") from exc
                    await self._recover_from_challenge(path)
                    continue

                if raw.get("error"):
                    last_error = CarGrTransportError(str(raw.get("error")))
                    logger.warning("Browser fetch error for %s: %s", path, raw.get("error"))
                    challenge_recoveries += 1
                    if challenge_recoveries > self.settings.max_retries + 1:
                        raise CarGrTransportError(f"Browser fetch failed: {raw.get('error')}")
                    await self._recover_from_challenge(path)
                    continue

                status = int(raw.get("status") or 0)
                text = raw.get("text") or ""
                content_type = (raw.get("contentType") or "").lower()
                try:
                    parsed = json.loads(text)
                except Exception:
                    parsed = None

                if parsed is not None and isinstance(parsed, (dict, list)):
                    self._last_request_at = time.monotonic()
                    return JsonResponse(status=status, data=parsed, url=raw.get("url"))

                kind = classify_non_json_response(status, text)
                logger.warning(
                    "Non-JSON response from %s: status=%s content_type=%s kind=%s",
                    path,
                    status,
                    content_type,
                    kind,
                )
                if kind == "blocked_ip":
                    raise CarGrBlockedError(
                        "car.gr blocked this IP/browser session (HTTP %s). "
                        "Try again later from a different network or a normal Chrome session." % status,
                        blocked_ip=True,
                    )
                if kind == "challenge":
                    challenge_recoveries += 1
                    if challenge_recoveries > self.settings.max_retries + 1:
                        raise CarGrBlockedError(
                            "Cloudflare challenge did not clear. Use a real headed Chrome session; "
                            "headless browsers and some IPs are blocked by car.gr."
                        )
                    await self._recover_from_challenge(path)
                    continue
                if kind == "rate_limited":
                    retries += 1
                    if retries > self.settings.max_retries:
                        raise CarGrUpstreamError("car.gr rate limited the request (HTTP 429).")
                    await asyncio.sleep(self.settings.retry_backoff_s * retries)
                    continue
                if kind == "server_error":
                    retries += 1
                    if retries > self.settings.max_retries:
                        raise CarGrUpstreamError(f"car.gr returned HTTP {status} for {path}.")
                    await asyncio.sleep(self.settings.retry_backoff_s)
                    continue
                raise CarGrUpstreamError(
                    f"car.gr returned non-JSON response (HTTP {status}, {content_type or 'unknown content type'}) "
                    f"for {path}."
                )

            if last_error is not None:
                raise CarGrTransportError(str(last_error)) from last_error
            raise CarGrUpstreamError(f"Failed to fetch {path} from car.gr.")

    async def _respect_rate_limit(self) -> None:
        interval = max(0.0, self.settings.min_request_interval_s)
        elapsed = time.monotonic() - self._last_request_at
        if interval and elapsed < interval:
            await asyncio.sleep(interval - elapsed)
        self._last_request_at = time.monotonic()

    async def _evaluate_fetch(self, path: str) -> dict[str, Any]:
        if self._page is None or self._page.is_closed():
            await self._restart_page()
        return await self._page.evaluate(_FETCH_JS, path)

    async def _restart_page(self) -> None:
        if self._context is None:
            await self._cleanup()
            await self.start()
            return
        try:
            self._page = await self._context.new_page()
            await self._load_bootstrap(self._page)
        except Exception as exc:
            raise CarGrTransportError(f"Could not recreate browser page: {exc}") from exc

    async def _recover_from_challenge(self, target_path: str | None = None) -> None:
        """Visit real car.gr pages so Cloudflare's JS challenge can complete."""
        logger.info("Attempting Cloudflare clearance via real page navigation")
        if self._page is None or self._page.is_closed():
            await self._restart_page()
        page = self._page

        # The category page is a harmless entry point. If Cloudflare presents
        # its managed challenge, headed Chrome executes it automatically.
        await self._navigate_and_wait(f"{self.base_url}/classifieds/cars/")

        # Some endpoints (notably listing details) also require a clearance
        # cookie issued while visiting an actual listing page. Find a current
        # listing from the public search endpoint and visit it.
        listing_path: str | None = None
        try:
            probe = await page.evaluate(
                """async (path) => {
                    try {
                        const r = await fetch(path, {
                            credentials: 'same-origin',
                            headers: { 'Accept': 'application/json' },
                        });
                        const t = await r.text();
                        let j = null; try { j = JSON.parse(t); } catch (e) {}
                        if (!j || !j.data || !j.data.results) return null;
                        const rows = j.data.results.rows || [];
                        for (const row of rows) {
                            if (row && row.seo_url && row.seo_url.indexOf('/view/') !== -1) {
                                return row.seo_url.split('?')[0];
                            }
                        }
                    } catch (e) {}
                    return null;
                }""",
                "/api/classifieds/search/results/?category=15001&pg=1&sort=dm",
            )
            if probe:
                listing_path = str(probe)
        except Exception as exc:
            logger.debug("Could not probe listing path during clearance: %s", exc)

        if listing_path:
            await self._navigate_and_wait(f"{self.base_url}{listing_path}")
            # Give the clearance cookie a moment to become usable for fetch().
            await asyncio.sleep(1.0)
            return

        if target_path:
            # As a last resort, try the listing's public view page if the API
            # target was a classified detail endpoint.
            parts = target_path.strip("/").split("/")
            if len(parts) >= 3 and parts[0] == "api" and parts[1] == "classifieds" and parts[2].isdigit():
                listing_id = parts[2]
                for prefix in ("/classifieds/cars/view/", "/classifieds/bikes/view/"):
                    try:
                        await self._navigate_and_wait(f"{self.base_url}{prefix}{listing_id}")
                        return
                    except CarGrBlockedError:
                        raise
                    except Exception:
                        continue

    async def _navigate_and_wait(self, url: str) -> None:
        page = self._page
        if page is None:
            raise CarGrTransportError("Browser page is not available")
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=self.settings.navigation_timeout_ms)
        except Exception as exc:
            logger.debug("Navigation to %s raised %s (will inspect page state)", url, exc)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.clearance_timeout_s
        last_state = ("", "")
        while loop.time() < deadline:
            try:
                state = await page.evaluate(
                    """() => ({
                        title: document.title || '',
                        body: (document.body && document.body.innerText ? document.body.innerText : '').slice(0, 1200),
                        url: location.href,
                    })"""
                )
            except Exception:
                await asyncio.sleep(0.8)
                continue
            title = str(state.get("title") or "")
            body = str(state.get("body") or "")
            lowered = f"{title}\n{body}".lower()
            is_challenge = any(marker in lowered for marker in _CHALLENGE_MARKERS)
            if not is_challenge and any(marker in lowered for marker in _IP_BLOCK_MARKERS):
                raise CarGrBlockedError(
                    "car.gr blocked this IP/browser session while loading a page.", blocked_ip=True
                )
            if not is_challenge and title:
                # Challenge solved (or the page simply never challenged us).
                if (title, body[:80]) != last_state:
                    logger.info("Clearance page settled: %s (%s)", title, state.get("url"))
                await asyncio.sleep(0.6)
                return
            if (title, body[:80]) != last_state:
                logger.debug("Waiting for challenge page: %s", title)
                last_state = (title, body[:80])
            await asyncio.sleep(0.8)

        raise CarGrBlockedError(
            "Timed out waiting for car.gr / Cloudflare challenge to clear. "
            "A visible or offscreen headed real Chrome session is required."
        )

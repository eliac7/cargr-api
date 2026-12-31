"""Configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _float_env(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _optional_str_env(name: str, default: str | None) -> str | None:
    raw = os.getenv(name)
    if raw is None:
        return default
    raw = raw.strip()
    return raw or None


@dataclass(frozen=True)
class Settings:
    # Upstream
    base_url: str = "https://www.car.gr"
    max_pages: int = 300

    transport: str = "http"
    warm_headless: bool = True
    session_path: str | None = None
    http_timeout_s: float = 30.0

    # Browser transport
    browser_channel: str | None = "chrome"
    chrome_executable: str | None = None
    headless: bool = False
    offscreen: bool = True
    browser_no_sandbox: bool = False
    browser_disable_dev_shm: bool = False
    browser_disable_crashpad: bool = False
    locale: str = "el-GR"
    timezone_id: str = "Europe/Athens"
    viewport_width: int = 1280
    viewport_height: int = 900
    browser_timeout_ms: int = 45_000
    navigation_timeout_ms: int = 60_000
    clearance_timeout_s: float = 30.0
    min_request_interval_s: float = 0.8
    max_retries: int = 2
    retry_backoff_s: float = 2.0

    # Cache
    filter_ttl_s: int = 3600
    search_ttl_s: int = 120
    detail_ttl_s: int = 300
    make_ttl_s: int = 3600
    suggest_ttl_s: int = 600
    cache_maxsize: int = 512
    warm_on_startup: bool = True

    @classmethod
    def from_env(cls) -> "Settings":
        transport = (
            (_optional_str_env("CARGR_TRANSPORT", cls.transport) or cls.transport)
            .strip()
            .lower()
        )
        if transport not in {"http", "browser"}:
            raise ValueError(
                f"Invalid CARGR_TRANSPORT={transport!r}; expected 'http' or 'browser'."
            )
        return cls(
            base_url=_optional_str_env("CARGR_BASE_URL", cls.base_url) or cls.base_url,
            max_pages=_int_env("CARGR_MAX_PAGES", cls.max_pages),
            transport=transport,
            warm_headless=_bool_env("CARGR_WARM_HEADLESS", cls.warm_headless),
            session_path=_optional_str_env("CARGR_SESSION_PATH", cls.session_path),
            http_timeout_s=_float_env("CARGR_HTTP_TIMEOUT_S", cls.http_timeout_s),
            browser_channel=_optional_str_env(
                "CARGR_BROWSER_CHANNEL", cls.browser_channel
            ),
            chrome_executable=_optional_str_env(
                "CARGR_CHROME_EXECUTABLE", cls.chrome_executable
            ),
            headless=_bool_env("CARGR_HEADLESS", cls.headless),
            offscreen=_bool_env("CARGR_OFFSCREEN", cls.offscreen),
            browser_no_sandbox=_bool_env(
                "CARGR_BROWSER_NO_SANDBOX", cls.browser_no_sandbox
            ),
            browser_disable_dev_shm=_bool_env(
                "CARGR_BROWSER_DISABLE_DEV_SHM", cls.browser_disable_dev_shm
            ),
            browser_disable_crashpad=_bool_env(
                "CARGR_BROWSER_DISABLE_CRASHPAD", cls.browser_disable_crashpad
            ),
            locale=_optional_str_env("CARGR_LOCALE", cls.locale) or cls.locale,
            timezone_id=_optional_str_env("CARGR_TIMEZONE", cls.timezone_id)
            or cls.timezone_id,
            viewport_width=_int_env("CARGR_VIEWPORT_WIDTH", cls.viewport_width),
            viewport_height=_int_env("CARGR_VIEWPORT_HEIGHT", cls.viewport_height),
            browser_timeout_ms=_int_env(
                "CARGR_BROWSER_TIMEOUT_MS", cls.browser_timeout_ms
            ),
            navigation_timeout_ms=_int_env(
                "CARGR_NAVIGATION_TIMEOUT_MS", cls.navigation_timeout_ms
            ),
            clearance_timeout_s=_float_env(
                "CARGR_CLEARANCE_TIMEOUT_S", cls.clearance_timeout_s
            ),
            min_request_interval_s=_float_env(
                "CARGR_MIN_REQUEST_INTERVAL_S", cls.min_request_interval_s
            ),
            max_retries=_int_env("CARGR_MAX_RETRIES", cls.max_retries),
            retry_backoff_s=_float_env("CARGR_RETRY_BACKOFF_S", cls.retry_backoff_s),
            filter_ttl_s=_int_env("CARGR_FILTER_TTL_S", cls.filter_ttl_s),
            search_ttl_s=_int_env("CARGR_SEARCH_TTL_S", cls.search_ttl_s),
            detail_ttl_s=_int_env("CARGR_DETAIL_TTL_S", cls.detail_ttl_s),
            make_ttl_s=_int_env("CARGR_MAKE_TTL_S", cls.make_ttl_s),
            suggest_ttl_s=_int_env("CARGR_SUGGEST_TTL_S", cls.suggest_ttl_s),
            cache_maxsize=_int_env("CARGR_CACHE_MAXSIZE", cls.cache_maxsize),
            warm_on_startup=_bool_env("CARGR_WARM_ON_STARTUP", cls.warm_on_startup),
        )

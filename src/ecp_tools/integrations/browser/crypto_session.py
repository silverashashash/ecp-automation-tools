from __future__ import annotations

import json
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from DrissionPage import Chromium, ChromiumOptions


class SessionState(str, Enum):
    BROWSER_STOPPED = "browser_stopped"
    NEEDS_LOGIN = "needs_login"
    READY = "ready"


@dataclass(frozen=True)
class SessionStatus:
    state: SessionState
    message: str
    current_url: str = ""


@dataclass(frozen=True)
class SiteBrowserProfile:
    site: str
    host: str
    login_url: str
    debug_port: int
    profile_path: Path
    browser_path: str | None = None


class BrowserCryptoSession:
    """Dedicated Chrome session; credentials live only inside method calls."""

    def __init__(self, profile: SiteBrowserProfile) -> None:
        self.profile = profile
        self.host = profile.host.rstrip("/")
        self.login_url = profile.login_url
        self.debug_port = profile.debug_port
        self.profile_path = Path(profile.profile_path)
        self.browser_path = profile.browser_path or os.environ.get("ECP_TOOLS_CHROME_PATH")
        self._browser: Chromium | None = None

    def _resolve_browser_path(self) -> str | None:
        if self.browser_path and Path(self.browser_path).is_file():
            return self.browser_path
        import shutil
        import sys

        if sys.platform.startswith("linux"):
            for cmd in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable"):
                found = shutil.which(cmd)
                if found:
                    return found
            for candidate in (
                "/usr/bin/chromium-browser",
                "/usr/bin/chromium",
                "/usr/bin/google-chrome",
            ):
                if Path(candidate).is_file():
                    return candidate
        return None

    def _options(self) -> ChromiumOptions:
        import sys

        self.profile_path.mkdir(parents=True, exist_ok=True)
        options = ChromiumOptions().set_local_port(self.debug_port)
        options.set_user_data_path(str(self.profile_path))
        resolved_path = self._resolve_browser_path()
        if resolved_path:
            options.set_browser_path(resolved_path)
        if sys.platform.startswith("linux"):
            # 麒麟 ARM64 / X11 环境下禁用 GPU，防止窗口可见但无法输入
            options.set_argument("--disable-gpu")
        return options

    def browser(self) -> Chromium:
        if self._browser is None:
            self._browser = Chromium(addr_or_opts=self._options())
        return self._browser

    def _tabs(self) -> list[Any]:
        browser = self.browser()
        try:
            tabs = list(browser.get_tabs())
        except Exception:
            try:
                tabs = list(browser.tabs)
            except Exception:
                try:
                    tabs = [browser.latest_tab]
                except Exception:
                    tabs = []
        return tabs

    def page(self, require_crypto: bool = False):
        wanted_host = urlparse(self.host).netloc.lower()
        host_tabs = []
        tabs = self._tabs()
        if not tabs:
            if require_crypto:
                raise RuntimeError(
                    f"{self.profile.site.upper()} 专用浏览器没有可用页面"
                )
            return self.browser().new_tab(self.login_url)
        for tab in tabs:
            try:
                if urlparse(str(tab.url or "")).netloc.lower() != wanted_host:
                    continue
                host_tabs.append(tab)
                if not require_crypto or tab.run_js(
                    "return typeof sm4Encrypt === 'function' && "
                    "typeof SG_SM4decrypt === 'function' && "
                    "typeof getSM4Key === 'function';",
                    timeout=10,
                ):
                    return tab
            except Exception:
                continue
        if require_crypto:
            raise RuntimeError(f"{self.profile.site.upper()} 页面加密函数尚未就绪")
        return host_tabs[-1] if host_tabs else self.browser().latest_tab

    def open_browser(self) -> None:
        page = self.page()
        if urlparse(str(page.url or "")).netloc.lower() != urlparse(self.host).netloc.lower():
            page.get(self.login_url)
        try:
            page.set.window.max()
        except Exception:
            pass

    def open_login_browser(self) -> None:
        self.open_browser()

    def token(self) -> str:
        raw = self.page(require_crypto=True).session_storage(item="token")
        if not raw:
            raise RuntimeError(f"{self.profile.site.upper()} 会话未登录或已失效")
        value = json.loads(raw) if isinstance(raw, str) else raw
        token = value.get("tokenId") if isinstance(value, dict) else None
        if not token:
            raise RuntimeError(f"{self.profile.site.upper()} 会话中未找到有效 token")
        return str(token)

    def cookie_header(self) -> str:
        rows = self.page(require_crypto=True).cookies()
        cookies = [
            f"{row['name']}={row['value']}"
            for row in rows
            if isinstance(row, dict) and row.get("name") and row.get("value")
        ]
        if not cookies:
            raise RuntimeError(f"{self.profile.site.upper()} 会话中未找到有效 cookie")
        return "; ".join(cookies)

    def status(self) -> SessionStatus:
        label = self.profile.site.upper()
        if self._browser is None:
            return SessionStatus(SessionState.BROWSER_STOPPED, f"{label} 专用浏览器未启动")
        try:
            page = self.page(require_crypto=True)
            url = str(page.url or "")
            self.token()
            self.cookie_header()
            return SessionStatus(SessionState.READY, f"{label} 已登录", url)
        except Exception as exc:
            text = str(exc)
            if "Browser" in text or "connect" in text.lower() or "浏览器" in text:
                return SessionStatus(SessionState.BROWSER_STOPPED, f"{label} 专用浏览器未启动")
            return SessionStatus(SessionState.NEEDS_LOGIN, f"{label} 需要在专用浏览器中登录")

    def encrypt(self, payload: str) -> str:
        result = self.page(require_crypto=True).run_js(
            "return sm4Encrypt(arguments[0], getSM4Key());", payload, timeout=60
        )
        if not result:
            raise RuntimeError(f"{self.profile.site.upper()} 请求加密失败")
        return str(result)

    def decrypt(self, payload: str, *, timeout_seconds: int = 60) -> str:
        result: Any = self.page(require_crypto=True).run_js(
            "return SG_SM4decrypt(arguments[0], getSM4Key());", payload, timeout=timeout_seconds
        )
        if result is None:
            raise RuntimeError(f"{self.profile.site.upper()} 响应解密失败")
        return str(result)

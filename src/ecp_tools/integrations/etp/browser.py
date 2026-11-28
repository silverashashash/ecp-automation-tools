from __future__ import annotations

from pathlib import Path

from ecp_tools.integrations.browser import (
    BrowserCryptoSession,
    SessionState,
    SessionStatus,
    SiteBrowserProfile,
)


class EtpSession(BrowserCryptoSession):
    """Backward-compatible ETP session backed by the shared browser layer."""

    def __init__(
        self,
        *,
        host: str,
        login_url: str,
        debug_port: int,
        profile_path: Path,
        browser_path: str | None = None,
    ) -> None:
        super().__init__(
            SiteBrowserProfile(
                site="etp",
                host=host.rstrip("/"),
                login_url=login_url,
                debug_port=debug_port,
                profile_path=Path(profile_path),
                browser_path=browser_path,
            )
        )


__all__ = ["EtpSession", "SessionState", "SessionStatus"]

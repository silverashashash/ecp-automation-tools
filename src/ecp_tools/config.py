from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = int(raw)
    if not 1 <= value <= 65535:
        raise ValueError(f"{name} must be between 1 and 65535")
    return value


@dataclass(frozen=True)
class Settings:
    data_root: Path
    database_path: Path
    upload_root: Path
    task_root: Path
    report_root: Path
    download_root: Path
    log_root: Path
    browser_root: Path
    etp_host: str
    etp_login_url: str
    etp_chrome_port: int
    web_host: str
    web_port: int
    max_upload_files: int
    max_upload_bytes: int

    @classmethod
    def from_env(cls) -> "Settings":
        data_root = Path(
            os.environ.get("ECP_TOOLS_DATA_ROOT", "~/ECPToolsData")
        ).expanduser().resolve()
        etp_host = os.environ.get(
            "ECP_TOOLS_ETP_HOST", "https://sgccetp.com.cn"
        ).rstrip("/")
        return cls(
            data_root=data_root,
            database_path=data_root / "app.db",
            upload_root=data_root / "uploads",
            task_root=data_root / "tasks",
            report_root=data_root / "reports",
            download_root=data_root / "downloads",
            log_root=data_root / "logs",
            browser_root=data_root / "browser" / "etp",
            etp_host=etp_host,
            etp_login_url=os.environ.get("ECP_TOOLS_ETP_LOGIN_URL", etp_host),
            etp_chrome_port=_env_int("ECP_TOOLS_ETP_CHROME_PORT", 51917),
            web_host=os.environ.get("ECP_TOOLS_WEB_HOST", "127.0.0.1"),
            web_port=_env_int("ECP_TOOLS_WEB_PORT", 18765),
            max_upload_files=int(os.environ.get("ECP_TOOLS_MAX_UPLOAD_FILES", "50")),
            max_upload_bytes=int(
                os.environ.get("ECP_TOOLS_MAX_UPLOAD_BYTES", str(30 * 1024 * 1024))
            ),
        )

    def ensure_directories(self) -> None:
        for path in (
            self.data_root,
            self.upload_root,
            self.task_root,
            self.report_root,
            self.download_root,
            self.log_root,
            self.browser_root,
        ):
            path.mkdir(parents=True, exist_ok=True)

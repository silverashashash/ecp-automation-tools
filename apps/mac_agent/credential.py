from __future__ import annotations

import subprocess


_SECURITY = "/usr/bin/security"
_SERVICE = "com.ecptools.desktop-agent"
_ACCOUNT = "device-secret"


def save_credential(secret: str) -> None:
    result = subprocess.run(
        [
            _SECURITY,
            "add-generic-password",
            "-U",
            "-s",
            _SERVICE,
            "-a",
            _ACCOUNT,
            "-w",
            secret,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("无法把设备凭据保存到 macOS Keychain")


def load_credential() -> str | None:
    result = subprocess.run(
        [
            _SECURITY,
            "find-generic-password",
            "-s",
            _SERVICE,
            "-a",
            _ACCOUNT,
            "-w",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def delete_credential() -> None:
    subprocess.run(
        [
            _SECURITY,
            "delete-generic-password",
            "-s",
            _SERVICE,
            "-a",
            _ACCOUNT,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )


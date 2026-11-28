from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlparse

import requests
import urllib3

from ecp_tools.tasks import OperationLevel

from .crypto_session import BrowserCryptoSession


urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


@dataclass(frozen=True)
class SiteRequestProfile:
    host: str
    base_path: str
    referer_path: str
    page_from_index: str
    sys_flag: str = "100043016"


def _parse_json_object(raw: str) -> Mapping[str, Any]:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match is None:
            raise RuntimeError("网站响应中未找到 JSON") from None
        value = json.loads(match.group(0))
    if not isinstance(value, Mapping):
        raise RuntimeError("网站响应不是 JSON 对象")
    return value


class EncryptedSiteClient:
    def __init__(
        self,
        profile: SiteRequestProfile,
        session: BrowserCryptoSession,
        *,
        timeout_seconds: int = 600,
        decrypt_timeout_seconds: int = 60,
    ) -> None:
        self.profile = profile
        self.session = session
        self.timeout_seconds = timeout_seconds
        self.decrypt_timeout_seconds = decrypt_timeout_seconds
        self._http = requests.Session()

    def _headers(self, token: str) -> dict[str, str]:
        host = self.profile.host.rstrip("/")
        parsed = urlparse(host)
        return {
            "Accept": "application/json, text/plain, */*",
            "Cookie": self.session.cookie_header(),
            "Host": parsed.netloc,
            "Origin": host,
            "Referer": f"{host}{self.profile.referer_path}",
            "User-Agent": "Mozilla/5.0 AppleWebKit/537.36 Chrome Safari/537.36",
            "content-type": "application/json",
            "pageFromIndex": self.profile.page_from_index,
            "sysFlag": self.profile.sys_flag,
            "token": token,
        }

    def post(
        self,
        path: str,
        payload: Mapping[str, Any],
        operation_level: OperationLevel = OperationLevel.READ,
    ) -> Mapping[str, Any]:
        token = self.session.token()
        body = dict(payload)
        body.setdefault("token", token)
        body.setdefault("pageFromIndex", self.profile.page_from_index)
        body.setdefault("sysFlag", self.profile.sys_flag)
        encrypted = self.session.encrypt(f"{token}{json.dumps(body, ensure_ascii=False)}")
        retries = 0 if operation_level is OperationLevel.WRITE else 1
        req_timeout = (10, 120) if operation_level is OperationLevel.WRITE else (10, 45)
        if self.profile.host == "https://ecp.sgcc.com.cn":
            req_timeout = (10, self.timeout_seconds)
        response: requests.Response | None = None
        url = f"{self.profile.host.rstrip('/')}{self.profile.base_path}{path}"
        for attempt in range(retries + 1):
            try:
                response = self._http.post(
                    url,
                    headers=self._headers(token),
                    data=encrypted,
                    verify=False,
                    timeout=req_timeout,
                )
                response.raise_for_status()
                break
            except requests.RequestException:
                if attempt >= retries:
                    raise
                time.sleep(1.5)
        if response is None:
            raise RuntimeError("网站请求没有返回结果")
        raw_response = response.text
        try:
            transport_value = json.loads(raw_response)
        except json.JSONDecodeError:
            transport_value = raw_response
        if isinstance(transport_value, Mapping):
            return transport_value
        encrypted_response = transport_value if isinstance(transport_value, str) else raw_response
        if not encrypted_response.strip():
            raise RuntimeError(f"接口 {path} 返回空响应，请确认登录态或项目阶段")
        return _parse_json_object(
            self.session.decrypt(encrypted_response, timeout_seconds=self.decrypt_timeout_seconds)
        )

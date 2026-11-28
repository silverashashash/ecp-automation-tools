from ecp_tools.integrations.browser import SiteRequestProfile


ECP_EXTERNAL = SiteRequestProfile(
    host="https://ecp.sgcc.com.cn",
    base_path="/ecp2.0",
    referer_path="/ecp2.0/evaluate/",
    page_from_index="1@evabid_bidding",
)
ECP_LOGIN_URL = "https://ecp.sgcc.com.cn/isc/newlogin.html"


def business_base_path(site: str, session_host: str) -> str:
    """Resolve the business prefix only for a browser session on the selected site."""
    is_ecp_host = session_host.rstrip("/") == ECP_EXTERNAL.host
    if site not in {"ecp", "etp"} or (site == "ecp") != is_ecp_host:
        raise ValueError(f"所选站点 {site.upper()} 与浏览器会话地址 {session_host} 不一致")
    return ECP_EXTERNAL.base_path if is_ecp_host else ""

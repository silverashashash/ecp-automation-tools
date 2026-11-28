from __future__ import annotations

import argparse
import threading
import time
import webbrowser

import uvicorn

from ecp_tools.config import Settings

from .app import create_local_app


def main() -> None:
    settings = Settings.from_env()
    parser = argparse.ArgumentParser(description="ECP/ETP 本地一体全栈工作台")
    parser.add_argument(
        "--host",
        default=settings.web_host,
        help="监听地址，默认 127.0.0.1（仅本机）；传 0.0.0.0 可临时局域网共享",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.web_port,
        help="监听端口，默认 18765",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="启动后自动在系统默认浏览器打开工作台",
    )
    args = parser.parse_args()

    if args.open:
        target_host = "127.0.0.1" if args.host in {"0.0.0.0", "::"} else args.host
        url = f"http://{target_host}:{args.port}"

        def _open_later() -> None:
            time.sleep(1.0)
            webbrowser.open(url)

        threading.Thread(target=_open_later, daemon=True).start()

    uvicorn.run(
        create_local_app(settings),
        host=args.host,
        port=args.port,
        log_level="info",
    )


if __name__ == "__main__":
    main()

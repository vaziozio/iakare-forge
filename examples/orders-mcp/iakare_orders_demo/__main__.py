from __future__ import annotations

import argparse

import uvicorn

from iakare_orders_demo.server import app_from_env


def main() -> None:
    parser = argparse.ArgumentParser(description="Example orders MCP server (fictional store)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    uvicorn.run(app_from_env(), host=args.host, port=args.port, server_header=False)


if __name__ == "__main__":
    main()

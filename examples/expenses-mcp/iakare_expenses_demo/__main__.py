from __future__ import annotations

import argparse
import sys

import uvicorn


def main() -> None:
    parser = argparse.ArgumentParser(description="Expenses example (fictional company): MCP server, parser service, limits CSV")
    parser.add_argument("service", choices=["mcp", "parser", "limits-csv"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--lang", choices=["pt", "en"], default="pt", help="limits-csv: the edition of the table")
    args = parser.parse_args()
    if args.service == "limits-csv":
        from iakare_expenses_demo.limits import csv_text

        sys.stdout.buffer.write(csv_text(args.lang).encode())
        return
    if args.service == "mcp":
        from iakare_expenses_demo.server import app_from_env

        uvicorn.run(app_from_env(), host=args.host, port=args.port, server_header=False)
    else:
        from iakare_expenses_demo.parser import app_from_env as parser_app

        uvicorn.run(parser_app(), host=args.host, port=args.port, server_header=False)


if __name__ == "__main__":
    main()

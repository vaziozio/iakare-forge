"""`iakare-mcp`: serves the Forge's tools over stdio. Started by the MCP client; stdout belongs to the protocol."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from iakare_core.eval_cli import Api, ApiError, auth_headers
from iakare_mcp.client import ReadOnlyForge
from iakare_mcp.server import build_server


def main() -> None:
    url = os.environ.get("IAKARE_API_URL", "http://127.0.0.1:8000")
    try:
        auth_headers(url)  # refuse now, not at the first call, a token that would go over plain http
        forge = ReadOnlyForge(Api(url), project=os.environ.get("IAKARE_MCP_PROJECT") or None)
    except ApiError as exc:
        sys.exit(f"iakare-mcp: {exc}")
    build_server(forge, root=Path.cwd()).run("stdio")


if __name__ == "__main__":
    main()

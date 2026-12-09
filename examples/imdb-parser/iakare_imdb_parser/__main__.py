from __future__ import annotations

import argparse
import logging

import uvicorn

from iakare_imdb_parser.app import app_from_env


def main() -> None:
    parser = argparse.ArgumentParser(description="Example parser service: one year of the IMDb dataset (CSV) as sections")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8092)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app_from_env(), host=args.host, port=args.port, server_header=False)


if __name__ == "__main__":
    main()

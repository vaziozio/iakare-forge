"""Run the job worker in a process of its own (ADR-0042): `python -m iakare_api.worker [--lanes "ingest,reindex:4"]`.

Start the API with `IAKARE_WORKER_ENABLED=false` (or with lanes for the other kinds) and run one or more of these
processes against the same database: claims are conditional updates, so no job runs twice. The settings are the API's
(`IAKARE_*` environment and `.env`); `--lanes` overrides `IAKARE_WORKER_LANES` for this process only and may name a
subset of the job kinds.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import signal
import sys

from iakare_api.config import get_settings
from iakare_api.db import Database
from iakare_api.runtime.deps import build_runtime
from iakare_api.runtime.worker import HANDLERS, Lane, WorkerPool, parse_lanes
from iakare_core.registry.loader import load_builtin_registry

log = logging.getLogger("iakare.worker")


def lanes_for(spec: str) -> list[Lane]:
    """Like `parse_lanes`, but a process may serve only some kinds: the missing ones are left to other processes."""
    named = {k.strip() for part in spec.split(";") for k in part.partition(":")[0].split(",") if k.strip()}
    rest = sorted(set(HANDLERS) - named)
    full = parse_lanes(spec + (f";{','.join(rest)}:1" if rest else ""))
    return [lane for lane in full if lane.kinds <= named]


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m iakare_api.worker", description="Run the Iakare job worker in a process of its own.")
    parser.add_argument("--lanes", help='e.g. "ingest,reindex:4" or "eval:2" (default: IAKARE_WORKER_LANES)')
    args = parser.parse_args(argv)
    settings = get_settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    lanes = lanes_for(args.lanes) if args.lanes else parse_lanes(settings.worker_lanes)
    db = Database(settings.database_url, settings.sqlite_busy_timeout_s)
    deps = build_runtime(settings)
    pool = WorkerPool(db, deps, load_builtin_registry(), lanes)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        with contextlib.suppress(NotImplementedError):  # Windows: Ctrl-C raises KeyboardInterrupt instead
            loop.add_signal_handler(sig, stop.set)
    pool.start()
    log.info("worker started: %s", "; ".join(f"{','.join(sorted(lane.kinds))}:{lane.concurrency}" for lane in lanes))
    try:
        await stop.wait()
    finally:
        await pool.stop()
        await deps.close()
        db.engine.dispose()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)

"""Prefect wrappers and the command line for the data-layer jobs in ``mandimind.pipelines.data``.

python -m mandimind.pipelines.data_flows backfill        # = make backfill   (offline)
python -m mandimind.pipelines.data_flows refresh         # = make refresh    (network)
python -m mandimind.pipelines.data_flows fetch-history   # = make fetch-history
python -m mandimind.pipelines.data_flows select-mandis   # = make select-mandis
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import asdict
from typing import Any

from prefect import flow, get_run_logger

from mandimind.common.config import get_settings
from mandimind.common.logging import configure_logging
from mandimind.pipelines import data


@flow(name="backfill")
def backfill_flow() -> dict[str, Any]:
    summary = data.build(get_settings())
    get_run_logger().info("built tables: %s", summary.tables)
    return asdict(summary)


@flow(name="refresh", retries=1, retry_delay_seconds=600)
async def refresh_flow() -> dict[str, Any]:
    run = await data.refresh(get_settings())
    if run.failures:
        get_run_logger().warning(
            "refresh finished with %d source failures: %s", len(run.failures), run.failures
        )
    return {"results": run.results, "failures": run.failures}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="mandimind-data")
    parser.add_argument(
        "command", choices=["backfill", "refresh", "fetch-history", "select-mandis"]
    )
    args = parser.parse_args(argv)
    settings = get_settings()
    configure_logging(settings.log_level, json=settings.log_json)
    result: Any
    if args.command == "backfill":
        result = asdict(data.build(settings))
    elif args.command == "refresh":
        run = asyncio.run(data.refresh(settings))
        result = {"results": run.results, "failures": run.failures}
    elif args.command == "fetch-history":
        run = asyncio.run(data.fetch_history(settings))
        result = {"results": run.results, "failures": run.failures}
    else:
        result = {"written": str(data.select_mandis(settings))}
    sys.stdout.write(json.dumps(result, indent=2, default=str) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

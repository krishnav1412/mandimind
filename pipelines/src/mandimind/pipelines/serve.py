"""Worker entry point: serve every scheduled deployment from this process.

``python -m mandimind.pipelines.serve`` (needs ``PREFECT_API_URL``).
"""

from __future__ import annotations

from typing import Any

from prefect import serve
from prefect.deployments.runner import RunnerDeployment

from mandimind.pipelines.data_flows import refresh_flow
from mandimind.pipelines.healthcheck import healthcheck_flow

#: name -> (flow, deployment name, cron). Times are UTC; 01:30 UTC is 07:00 IST, after
#: Agmarknet's overnight updates land on data.gov.in.
DEPLOYMENTS: dict[str, tuple[Any, str, str]] = {
    "healthcheck": (healthcheck_flow, "every-15-min", "*/15 * * * *"),
    "refresh": (refresh_flow, "daily-0700-ist", "30 1 * * *"),
}


def deployments() -> list[RunnerDeployment]:
    out = []
    for flow_obj, name, cron in DEPLOYMENTS.values():
        dep = flow_obj.to_deployment(name=name, cron=cron)
        # Called from sync code, Prefect returns the deployment itself rather than a coroutine.
        if not isinstance(dep, RunnerDeployment):
            msg = "expected a RunnerDeployment from a sync call"
            raise TypeError(msg)
        out.append(dep)
    return out


def main() -> None:
    serve(*deployments())


if __name__ == "__main__":
    main()

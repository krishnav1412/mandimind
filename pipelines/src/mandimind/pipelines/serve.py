"""Worker entry point: serve every scheduled deployment from this process.

``python -m mandimind.pipelines.serve`` (needs ``PREFECT_API_URL``).
"""

from __future__ import annotations

from prefect import serve
from prefect.deployments.runner import RunnerDeployment

from mandimind.pipelines.healthcheck import healthcheck_flow

DEPLOYMENTS = {
    "healthcheck": "*/15 * * * *",
}


def main() -> None:
    deployment = healthcheck_flow.to_deployment(
        name="every-15-min", cron=DEPLOYMENTS["healthcheck"]
    )
    # Called from sync code, Prefect returns the deployment itself rather than a coroutine.
    if not isinstance(deployment, RunnerDeployment):
        msg = "expected a RunnerDeployment from a sync call"
        raise TypeError(msg)
    serve(deployment)


if __name__ == "__main__":
    main()

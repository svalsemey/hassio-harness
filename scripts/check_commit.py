"""Check that the workflows of a commit have passed before its release.

The workflows a push starts are those that judge the code: the latest run of
each of them on the commit has to succeed, the nightly ones included, as they
reveal what changed outside the repository. Validate and Security always belong
to them, so that a commit they never checked is not released.
"""

import os
import sys
from typing import Final

from github_api import workflow_runs
from home_assistant import HarnessError

_EVENTS: Final = ("push", "schedule", "workflow_dispatch")
_REQUIRED: Final = frozenset(
    {".github/workflows/security.yml", ".github/workflows/validate.yml"}
)


def failures(commit: str, branch: str) -> list[str]:
    """Return what prevents the release of a commit of a branch."""
    runs = [
        run
        for run in workflow_runs(commit, f"branch={branch}")
        if run["event"] in _EVENTS
    ]
    latest = {run["path"]: run for run in reversed(runs)}
    return [
        f"{path} has not run on this commit"
        if (run := latest.get(path)) is None
        else f"{path} has not finished: {run['html_url']}"
        if run["status"] != "completed"
        else f"{path} ended with {run['conclusion']}: {run['html_url']}"
        for path in sorted(
            _REQUIRED | {run["path"] for run in runs if run["event"] == "push"}
        )
        if path not in latest or latest[path]["conclusion"] != "success"
    ]


def main() -> int:
    """Check the commit of the workflow."""
    try:
        errors = failures(os.environ["GITHUB_SHA"], os.environ["GITHUB_REF_NAME"])
    except (HarnessError, KeyError, TypeError) as err:
        errors = [f"The results of the workflows are unknown: {err!r}"]
    for error in errors:
        print(f"::error::{error}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())

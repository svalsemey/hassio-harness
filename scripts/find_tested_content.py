"""Find whether the content of a commit has already been tested.

A pull request is tested as merged into its base. Once it is merged by squash,
the commit of the default branch holds the same files as long as the pull
request was up to date: testing them again would give the same answer. Anything
else is tested: a commit pushed without a pull request, a base that moved
meanwhile, a run that failed, or one old enough for Home Assistant to have
changed since.
"""

from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sys
from typing import Final

from github_api import read, workflow_runs
from home_assistant import HarnessError

_MAX_AGE: Final = timedelta(hours=24)


def tested_in(commit: str, workflow: str) -> str | None:
    """Return the address of the run that tested the content of a commit, if any."""
    head = next(
        (
            pull["head"]["sha"]
            for pull in read(f"commits/{commit}/pulls")
            if pull["merged_at"] and pull["merge_commit_sha"] == commit
        ),
        None,
    )
    if head is None:
        return None
    merged = read(f"commits/{commit}")
    parents = [parent["sha"] for parent in merged["parents"]]
    if (
        len(parents) != 1
        or read(f"compare/{parents[0]}...{head}")["behind_by"]
        or read(f"commits/{head}")["commit"]["tree"] != merged["commit"]["tree"]
    ):
        return None
    run = next(
        (
            run
            for run in workflow_runs(head, "event=pull_request")
            if run["path"] == workflow
        ),
        None,
    )
    if (
        run is None
        or run["conclusion"] != "success"
        or datetime.now(UTC) - datetime.fromisoformat(run["updated_at"]) > _MAX_AGE
    ):
        return None
    return str(run["html_url"])


def main() -> int:
    """Write whether the commit of the workflow needs its tests."""
    # OWNER/REPOSITORY/PATH@REF, of the workflow of the integration.
    path = os.environ["GITHUB_WORKFLOW_REF"].partition("@")[0].split("/", 2)[2]
    try:
        run = tested_in(os.environ["GITHUB_SHA"], path)
    except (HarnessError, KeyError, TypeError, ValueError) as err:
        print(f"::warning::The tests run, as their last result is unknown: {err!r}")
        run = None
    if run is not None:
        print(f"::notice::The same content has already passed the tests: {run}")
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
        output.write(f"tested={str(run is not None).lower()}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

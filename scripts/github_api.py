"""Results of the workflows of a repository, read from the GitHub API."""

import json
import os
from typing import Any, Final

from home_assistant import HarnessError, fetch

_PAGE_SIZE: Final = 100


def read(path: str) -> Any:
    """Return the answer of the API about the repository of the workflow."""
    try:
        address = f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GH_REPO']}/{path}"
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
        }
    except KeyError as err:
        raise HarnessError(f"Missing environment variable: {err}") from err
    try:
        return json.loads(fetch(address, headers))
    except ValueError as err:
        raise HarnessError(f"Unreadable answer from {address}: {err}") from err


def workflow_runs(commit: str, query: str) -> list[dict[str, Any]]:
    """Return the runs of a commit that match a query, the latest first.

    A run started again counts from its latest attempt. An incomplete list is
    refused, as the missing runs could change the conclusion.
    """
    answer = read(f"actions/runs?head_sha={commit}&per_page={_PAGE_SIZE}&{query}")
    runs: list[dict[str, Any]] = answer["workflow_runs"]
    if answer["total_count"] > len(runs):
        raise HarnessError(f"More than {_PAGE_SIZE} runs for {commit}")
    return sorted(runs, key=lambda run: str(run["run_started_at"]), reverse=True)

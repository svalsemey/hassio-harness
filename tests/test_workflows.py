"""Tests of the steps of the reusable workflows."""

import json
import os
from pathlib import Path
import subprocess
from typing import Any, Final

import pytest
import yaml

ROOT: Final = Path(__file__).parent.parent
COMMIT: Final = "0123456789abcdef0123456789abcdef01234567"
# Stand-in of the GitHub CLI: it answers the API from files and records the rest.
GH: Final = """\
#!/usr/bin/env bash
set -euo pipefail
folder="$(dirname "$0")"
if [[ "$1" == api ]]; then
  case "$2" in
    */releases\\?*) answer=releases ;;
    */git/matching-refs/tags/*) answer=tags ;;
  esac
  [[ "$3" == --jq ]]
  exec jq --raw-output "$4" "${folder}/${answer}.json"
fi
echo "$*" >> "${folder}/calls"
"""


def publish(
    folder: Path, tag: str, releases: Any, tags: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run the publication step of the release workflow on a repository state."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text())
    steps = workflow["jobs"]["release"]["steps"]
    (script,) = (step["run"] for step in steps if step.get("id") == "publish")
    (folder / "gh").write_text(GH)
    (folder / "gh").chmod(0o755)
    (folder / "releases.json").write_text(json.dumps(releases))
    (folder / "tags.json").write_text(
        json.dumps([{"ref": f"refs/tags/{name}"} for name in tags])
    )
    return subprocess.run(
        ["bash", "-e", "-c", script],
        env={
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            "DOMAIN": "demo",
            "GH_REPO": "owner/demo",
            "GITHUB_SHA": COMMIT,
            "TAG": tag,
        },
        check=False,
        capture_output=True,
        text=True,
    )


def release(tag: str, *, draft: bool) -> dict[str, Any]:
    """Return a release as the API lists it."""
    return {"tag_name": tag, "draft": draft}


@pytest.mark.parametrize(
    ("tag", "tags", "options"),
    [
        ("v1.2.3", ["v1.2.2", "v1.2.3-beta.1"], ""),
        ("v1.2.3-beta.1", [], " --prerelease"),
    ],
)
def test_release_publication(
    tmp_path: Path, tag: str, tags: list[str], options: str
) -> None:
    """The draft gets its archive, then is published on the built commit."""
    releases = [release(tag, draft=True), release("v1.2.2", draft=False)]
    assert publish(tmp_path, tag, releases, tags).returncode == 0
    assert (tmp_path / "calls").read_text().splitlines() == [
        f"release upload {tag} dist/demo.zip --clobber",
        f"release edit {tag} --target {COMMIT} --draft=false{options}",
    ]


@pytest.mark.parametrize(
    ("releases", "tags", "error"),
    [
        ([], [], "No draft release for v1.2.3: save one, then run this workflow again"),
        (
            [release("v1.2.2", draft=True)],
            [],
            "No draft release for v1.2.3: save one, then run this workflow again",
        ),
        (
            [release("v1.2.3", draft=False)],
            ["v1.2.3"],
            "The release v1.2.3 is already published",
        ),
        (
            [release("v1.2.3", draft=True)] * 2,
            [],
            "Several releases for v1.2.3: keep a single draft",
        ),
        (
            [release("v1.2.3", draft=True)],
            ["v1.2.3"],
            "The tag v1.2.3 already exists: the release has to create it",
        ),
        ({"message": "Bad credentials"}, [], None),
    ],
)
def test_release_refusal(
    tmp_path: Path, releases: Any, tags: list[str], error: str | None
) -> None:
    """Nothing is added nor published when the draft or the tag is not as expected."""
    result = publish(tmp_path, "v1.2.3", releases, tags)
    assert result.returncode != 0
    assert result.stdout == (f"::error::{error}\n" if error else "")
    assert not (tmp_path / "calls").exists()

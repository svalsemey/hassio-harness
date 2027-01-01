"""Tests of the steps of the reusable workflows."""

import json
import os
from pathlib import Path
import re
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
    */releases/tags/*) answer=release ;;
    */pulls/7/files\\?*) answer=files ;;
  esac
  [[ "$3" == --jq ]]
  exec jq --raw-output "$4" "${folder}/${answer}.json"
fi
echo "$*" >> "${folder}/calls"
"""


def read_steps(path: str, job: str | None = None) -> list[dict[str, Any]]:
    """Return the steps of a job of a workflow, or those of an action."""
    content = yaml.safe_load((ROOT / ".github" / path).read_text())
    steps: list[dict[str, Any]] = (content["jobs"][job] if job else content["runs"])[
        "steps"
    ]
    return steps


def run_step(
    folder: Path,
    step: str,
    tag: str = "",
    job: tuple[str, str] = ("release.yml", "release"),
    **answers: Any,
) -> subprocess.CompletedProcess[str]:
    """Run a step of a workflow against the answers of the GitHub API."""
    steps = read_steps(f"workflows/{job[0]}", job[1])
    (script,) = (entry["run"] for entry in steps if entry.get("id") == step)
    (folder / "gh").write_text(GH)
    (folder / "gh").chmod(0o755)
    for name, answer in answers.items():
        (folder / f"{name}.json").write_text(json.dumps(answer))
    return subprocess.run(
        ["bash", "-e", "-c", script],
        env={
            "PATH": f"{folder}{os.pathsep}{os.environ['PATH']}",
            "DOMAIN": "demo",
            "GH_REPO": "owner/demo",
            "GITHUB_SHA": COMMIT,
            "PULL": "7",
            "TAG": tag,
        },
        check=False,
        capture_output=True,
        text=True,
    )


def publish(
    folder: Path, tag: str, releases: Any, tags: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run the publication step of the release workflow on a repository state."""
    refs = [{"ref": f"refs/tags/{name}"} for name in tags]
    return run_step(folder, "publish", tag, releases=releases, tags=refs)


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


@pytest.mark.parametrize(
    ("answer", "warned"),
    [({"immutable": True}, False), ({"immutable": False}, True), ({}, True)],
)
def test_release_immutability(
    tmp_path: Path, answer: dict[str, Any], warned: bool
) -> None:
    """A published release that is not known to be immutable raises a warning."""
    result = run_step(tmp_path, "immutability", "v1.2.3", release=answer)
    assert result.returncode == 0
    assert result.stdout.startswith("::warning::The release v1.2.3") is warned


def result(rule: str, line: int, **suppressions: Any) -> dict[str, Any]:
    """Return a result as CodeQL writes it."""
    location = {
        "artifactLocation": {"uri": "custom_components/demo/api.py"},
        "region": {"startLine": line},
    }
    return {
        "ruleId": rule,
        "locations": [{"physicalLocation": location}],
        **suppressions,
    }


def test_suppressed_alerts(tmp_path: Path) -> None:
    """An alert suppressed in the code is told, and left out of the results.

    CodeQL gives the other results an empty list of suppressions, or none at all
    when no result is suppressed.
    """
    workflow = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text())
    (script,) = (
        step["run"]
        for step in workflow["jobs"]["codeql"]["steps"]
        if step["name"] == "Leave out the alerts suppressed in the code"
    )
    kept = [result("py/open", 1, suppressions=[]), result("py/open", 2)]
    left = result("py/imposed", 3, suppressions=[{"kind": "inSource"}])
    (tmp_path / "python.sarif").write_text(
        json.dumps({"runs": [{"results": [kept[0], left, kept[1]]}]})
    )
    run = subprocess.run(
        ["bash", "-e", "-c", script],
        env={"PATH": os.environ["PATH"], "RESULTS": str(tmp_path)},
        check=True,
        capture_output=True,
        text=True,
    )
    assert run.stdout == (
        "::notice file=custom_components/demo/api.py,line=3::"
        "py/imposed is suppressed in the code\n"
    )
    assert [path.name for path in tmp_path.iterdir()] == ["python.sarif"]
    assert json.loads((tmp_path / "python.sarif").read_text()) == {
        "runs": [{"results": kept}]
    }


@pytest.mark.parametrize(
    ("files", "count"),
    [
        (
            [
                {"filename": "custom_components/demo/api.py"},
                {"filename": "docs/tests/a"},
            ],
            0,
        ),
        (
            [
                {"filename": "tests/test_init.py"},
                {"filename": ".github/workflows/validate.yml"},
                {"filename": "old.py", "previous_filename": "tests/old.py"},
                {"filename": "pyproject.toml"},
                {"filename": "README.md"},
            ],
            4,
        ),
    ],
)
def test_checks_changed_from_a_fork(
    tmp_path: Path, files: list[dict[str, str]], count: int
) -> None:
    """A pull request of a fork that changes what judges it raises a warning."""
    result = run_step(tmp_path, "fork", job=("security.yml", "code"), files=files)
    assert result.returncode == 0
    title = "::warning title=Checks changed from a fork::"
    assert result.stdout.startswith(f"{title}{count} files") is bool(count)
    assert bool(result.stdout) is bool(count)


def test_spared_tests() -> None:
    """A pull request, a nightly and a manual run never spare any test."""
    first, *others = read_steps("actions/tests/action.yml")
    assert first["if"] == "github.event_name == 'push'"
    assert {step["if"] for step in others} == {"steps.content.outputs.tested != 'true'"}


def test_tests_action() -> None:
    """The tests run the action of the harness, from its checkout."""
    *_, harness, tests = read_steps("workflows/validate.yml", "tests")
    assert tests["uses"] == f"./{harness['with']['path']}/.github/actions/tests"


def test_release_is_checked_first() -> None:
    """The workflows of the commit are checked before anything is built."""
    steps = read_steps("workflows/release.yml", "release")
    scripts = [step.get("run", "") for step in steps]
    (check,) = (i for i, run in enumerate(scripts) if "check_commit.py" in run)
    (build,) = (i for i, run in enumerate(scripts) if "build_release.py" in run)
    assert check < build


def test_no_python_version() -> None:
    """No workflow nor setting names the Python version Home Assistant chooses."""
    paths = [
        *(ROOT / ".github").rglob("*.yml"),
        *(ROOT / "template").rglob("*.yml.jinja"),
        *ROOT.glob("**/pyproject.toml*"),
        *ROOT.glob("template/*.md.jinja"),
    ]
    assert not [
        str(path.relative_to(ROOT))
        for path in paths
        if ".venv" not in path.parts and re.search(r"\b3\.1\d\b", path.read_text())
    ]

"""Tests of the Copier template."""

from collections.abc import Iterator
from itertools import product
import json
from pathlib import Path
import re
import subprocess
from typing import Any, Final

import copier
import pytest
import yaml

ROOT: Final = Path(__file__).parent.parent
GITHUB_ACTIONS: Final = 15368
WORKFLOWS: Final = ("preview", "release", "requirements", "security", "validate")
OWNED: Final = ("README.md", "hacs.json", "requirements_test.txt")
GUIDE: Final = "CONTRIBUTING.md"
SPECIFIC: Final = "\n## Specific to this integration\n"
MATRIX_VALUE: Final = re.compile(r"\$\{\{ matrix\.([\w-]+) \}\}")
# Values of a matrix when the integration leaves an input to its default.
MATRIX_DEFAULT: Final = re.compile(r"\$\{\{ fromJSON\(.* \|\| '(.+)'\) \}\}")
MATRIX_TEST: Final = re.compile(r"\$\{\{ matrix\.([\w-]+) == '([^']+)' \}\}")


def git(folder: Path, *arguments: str) -> str:
    """Run Git in a folder and return its output."""
    identity = ("-c", "user.name=Test", "-c", "user.email=test@example.invalid")
    return subprocess.run(
        ["git", *identity, *arguments],
        cwd=folder,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def commit(folder: Path, tag: str | None = None) -> None:
    """Commit every change of a folder, and tag it."""
    git(folder, "add", "--all")
    git(folder, "commit", "--quiet", "--message", "Change")
    if tag:
        git(folder, "tag", tag)


@pytest.fixture
def template(tmp_path: Path) -> Path:
    """Return a tagged copy of the harness, uncommitted changes included."""
    folder = tmp_path / "harness"
    folder.mkdir()
    files = git(ROOT, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    for name in filter(None, files.split("\0")):
        if (source := ROOT / name).is_file():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_bytes(source.read_bytes())
    git(folder, "init", "--quiet")
    commit(folder, "v1.0.0")
    return folder


def render(template: Path, folder: Path, **answers: Any) -> None:
    """Render the template."""
    copier.run_copy(
        str(template),
        folder,
        data={"domain": "demo_device", **answers},
        defaults=True,
        overwrite=True,
        quiet=True,
    )


@pytest.mark.parametrize("answers", [{}, {"skeleton": False, "run_tests": False}])
def test_render(template: Path, tmp_path: Path, answers: dict[str, Any]) -> None:
    """The workflows call existing ones, at the commit of the template."""
    render(template, project := tmp_path / "project", **answers)
    sha = git(template, "rev-parse", "HEAD").strip()
    tested = answers.get("run_tests", True)
    assert (project / ".github/workflows/preview.yml").exists() is tested
    for name in WORKFLOWS if tested else WORKFLOWS[1:]:
        text = (project / f".github/workflows/{name}.yml").read_text()
        (job,) = yaml.safe_load(text)["jobs"].values()
        path, _, reference = job["uses"].partition("@")
        assert reference == sha
        assert f"@{sha} # v1.0.0\n" in text
        called = template / path.removeprefix("svalsemey/hassio-harness/")
        # PyYAML reads the on key as a boolean.
        call = yaml.safe_load(called.read_text())[True]["workflow_call"] or {}
        assert job.get("with", {}).keys() <= call.get("inputs", {}).keys()
        # A job asking for more than its caller grants stops the whole workflow.
        granted = job["permissions"].items()
        for needed in yaml.safe_load(called.read_text())["jobs"].values():
            assert needed["permissions"].items() <= granted
    for path in project.rglob("*.json"):
        json.loads(path.read_text())
    assert (project / "custom_components").exists() is answers.get("skeleton", True)
    assert (project / "requirements_test.txt").exists() is tested


def read_workflow(folder: Path, name: str) -> dict[Any, Any]:
    """Return a workflow of a repository."""
    content = (folder / f".github/workflows/{name}.yml").read_text()
    return dict(yaml.safe_load(content))


def job_checks(folder: Path, name: str) -> Iterator[str]:
    """Yield the checks of a workflow, but those a matrix value allows to fail."""
    for job in read_workflow(folder, name)["jobs"].values():
        if "uses" in job:
            called = Path(job["uses"].partition("@")[0]).stem
            yield from (
                f"{job['name']} / {check}" for check in job_checks(ROOT, called)
            )
            continue
        matrix = {
            key: json.loads(default[1])
            if (default := MATRIX_DEFAULT.fullmatch(str(values)))
            else values
            for key, values in job.get("strategy", {}).get("matrix", {}).items()
        }
        optional = MATRIX_TEST.fullmatch(str(job.get("continue-on-error")))
        for values in (dict(zip(matrix, row)) for row in product(*matrix.values())):
            if optional is None or values[optional[1]] != optional[2]:
                yield MATRIX_VALUE.sub(r"{\1}", job["name"]).format_map(values)


def pull_request_checks(folder: Path, *names: str) -> list[str]:
    """Return the checks reported on every pull request.

    A workflow limited to some paths counts for none: once required, its checks
    would block the pull requests it does not run on.
    """
    return sorted(
        check
        for name in names
        # PyYAML reads the on key as a boolean.
        if "paths"
        not in (
            read_workflow(folder, name)[True].get("pull_request", {"paths": ()}) or {}
        )
        for check in job_checks(folder, name)
    )


def required_checks(name: str) -> list[str]:
    """Return the checks a reference ruleset requires, from GitHub Actions only."""
    rules = json.loads((ROOT / f"rulesets/{name}.json").read_text())["rules"]
    (rule,) = (rule for rule in rules if rule["type"] == "required_status_checks")
    required = rule["parameters"]["required_status_checks"]
    assert {check["integration_id"] for check in required} == {GITHUB_ACTIONS}
    return sorted(check["context"] for check in required)


@pytest.mark.parametrize("name", ["harness", "integration"])
def test_rulesets_require_an_up_to_date_branch(name: str) -> None:
    """What is merged is what was tested, whatever was merged meanwhile."""
    rules = json.loads((ROOT / f"rulesets/{name}.json").read_text())["rules"]
    (rule,) = (rule for rule in rules if rule["type"] == "required_status_checks")
    assert rule["parameters"]["strict_required_status_checks_policy"] is True


def test_harness_ruleset() -> None:
    """The ruleset of the harness requires the checks of its own workflow."""
    assert required_checks("harness") == pull_request_checks(ROOT, "ci")


def test_integration_ruleset(template: Path, tmp_path: Path) -> None:
    """The ruleset of an integration requires the checks of its workflows."""
    render(template, project := tmp_path / "project")
    assert required_checks("integration") == pull_request_checks(project, *WORKFLOWS)


@pytest.mark.parametrize(
    "answers",
    [
        {"domain": "Bad-Domain"},
        {"domain": "a; id"},
        {"name": 'A "quote"'},
        {"repository": "no-owner"},
        {"import_module": "os; id"},
        {"coverage": 101},
    ],
)
def test_invalid_answers(
    template: Path, tmp_path: Path, answers: dict[str, Any]
) -> None:
    """Answers that would break or alter the rendered files are refused."""
    with pytest.raises(ValueError):
        render(template, tmp_path / "project", **answers)


def test_adoption_keeps_owned_files(template: Path, tmp_path: Path) -> None:
    """An existing repository keeps the files it owns."""
    (project := tmp_path / "project").mkdir()
    for name in OWNED:
        (project / name).write_text("own")
    (project / "renovate.json").write_text("own")
    render(template, project, skeleton=False)
    assert {(project / name).read_text() for name in OWNED} == {"own"}
    assert "hassio-harness" in (project / "renovate.json").read_text()


@pytest.mark.parametrize("coverage", [95, 100])
def test_contributing(template: Path, tmp_path: Path, coverage: int) -> None:
    """The contributing guide describes the integration, and ends with its section."""
    render(template, project := tmp_path / "project", coverage=coverage)
    guide = (project / GUIDE).read_text()
    assert "custom_components/demo_device`" in guide
    assert f"{coverage}% in total." in guide
    assert ("above 95%" in guide) is (coverage < 100)
    assert guide.count(SPECIFIC) == 1
    assert "\n## " not in guide.partition(SPECIFIC)[2]
    assert "\n\n\n" not in guide


def test_contributing_without_tests(template: Path, tmp_path: Path) -> None:
    """The contributing guide of a repository without tests does not tell of them."""
    render(template, project := tmp_path / "project", skeleton=False, run_tests=False)
    guide = (project / GUIDE).read_text()
    assert "\n## Tests\n" not in guide
    assert "\n\n\n" not in guide


def test_update_keeps_contributing_section(template: Path, tmp_path: Path) -> None:
    """An update brings the shared guide, and keeps the section of the integration."""
    render(template, project := tmp_path / "project")
    git(project, "init", "--quiet")
    own = "\n### Tests\n\nThe device is simulated.\n"
    (guide := project / GUIDE).write_text(guide.read_text() + own)
    commit(project)

    source = template / f"template/{GUIDE}.jinja"
    head, heading, tail = source.read_text().partition(SPECIFIC)
    source.write_text(f"{head}## Added\n\nShared.\n{heading}{tail}")
    commit(template, "v1.1.0")
    copier.run_update(project, defaults=True, overwrite=True, quiet=True)

    text = guide.read_text()
    assert "## Added\n\nShared.\n" in text.partition(SPECIFIC)[0]
    assert text.endswith(own)
    assert not re.search("^<<<<<<<", text, re.MULTILINE)


def test_update_keeps_local_changes(template: Path, tmp_path: Path) -> None:
    """An update brings the managed files without undoing the local changes."""
    render(template, project := tmp_path / "project")
    git(project, "init", "--quiet")
    settings = project / "pyproject.toml"
    settings.write_text(settings.read_text() + "\n[tool.local]\nkept = true\n")
    sensor = project / "custom_components/demo_device/sensor.py"
    sensor.unlink()
    commit(project)

    for path in template.glob("template/**/*.jinja"):
        if path.name in {"validate.yml.jinja", "README.md.jinja", "sensor.py.jinja"}:
            path.write_text(path.read_text() + "# Changed\n")
    commit(template, "v1.1.0")
    copier.run_update(project, defaults=True, overwrite=True, quiet=True)

    workflow = (project / ".github/workflows/validate.yml").read_text()
    assert workflow.endswith("# Changed\n")
    assert "# v1.1.0" in workflow
    assert "[tool.local]" in settings.read_text()
    assert "# Changed" not in (project / "README.md").read_text()
    assert not sensor.exists()
    assert not re.search("^<<<<<<<", settings.read_text(), re.MULTILINE)

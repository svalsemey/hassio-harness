"""Tests of the Copier template."""

import json
from pathlib import Path
import re
import subprocess
from typing import Any, Final

import copier
import pytest
import yaml

ROOT: Final = Path(__file__).parent.parent
WORKFLOWS: Final = ("preview", "release", "requirements", "security", "validate")
OWNED: Final = ("README.md", "hacs.json", "requirements_test.txt")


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
        inputs = yaml.safe_load(called.read_text())[True]["workflow_call"]["inputs"]
        assert job.get("with", {}).keys() <= inputs.keys()
    for path in project.rglob("*.json"):
        json.loads(path.read_text())
    assert (project / "custom_components").exists() is answers.get("skeleton", True)
    assert (project / "requirements_test.txt").exists() is tested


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

"""Tests of the scripts run by the reusable workflows."""

from datetime import UTC, datetime, timedelta
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
import json
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from urllib.error import HTTPError, URLError
from zipfile import ZipFile

import audit_requirements as audit
import build_release as release
import check_commit
import find_tested_content as content
import github_api
import home_assistant
from home_assistant import HarnessError
import pytest
from requirement_names import package_name, pinned_versions
import select_environment as environment
import stable_python

DOMAIN = "demo"
URL = "https://example.com"


@pytest.fixture
def integration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Return a releasable integration, set as the working directory."""
    source = tmp_path / "custom_components" / DOMAIN
    (source / "translations").mkdir(parents=True)
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "x.pyc").touch()
    (source / "__init__.py").touch()
    (source / "translations" / "en.json").write_text("{}")
    write(source / "manifest.json", version="1.2.3", requirements=["demo>=1"])
    write(
        tmp_path / "hacs.json",
        homeassistant="2026.9",
        zip_release=True,
        filename="demo.zip",
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    return tmp_path


def write(path: Path, **content: Any) -> None:
    """Write a JSON object."""
    path.write_text(json.dumps(content))


def report(*vulnerabilities: str, name: str = "Demo.Package") -> str:
    """Return a pip-audit report holding a single package."""
    vulns = [
        {"id": item, "aliases": [f"CVE-{item}", "GHSA-x"], "fix_versions": ["2.0"]}
        for item in vulnerabilities
    ]
    return json.dumps(
        {"dependencies": [{"name": name, "version": "1.0", "vulns": vulns}]}
    )


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("PyTurboJPEG==1.8.3", "pyturbojpeg"),
        ("ruamel_yaml.clib>=1", "ruamel-yaml-clib"),
        ("package[extra]==1", "package"),
        ("# comment", None),
        ("-r other.txt", None),
        ("", None),
    ],
)
def test_package_name(line: str, name: str | None) -> None:
    """Names are normalized, lines without a requirement have none."""
    assert package_name(line) == name


def test_pinned_versions() -> None:
    """Only exact versions pin a package, whatever its comment or marker says."""
    lines = ["a==1", "b>=1", "c<2  # not ==2", 'd>=1; python_version == "3.14"']
    lines += ["E.f[x] == 1.0b2 ; sys_platform == 'linux'  # comment"]
    assert pinned_versions(lines) == {"a": "1", "e-f": "1.0b2"}


@pytest.mark.parametrize(
    ("requirements", "overrides"),
    [
        ("pytest-homeassistant\n", "pytest-homeassistant==2026.12.3\n"),
        (
            "# Comment\npytest_homeassistant[bluetooth]==2026.11.3\nAV==19.0.2\n"
            "habluetooth<10\nmypy==2.5.0\n",
            "pytest_homeassistant[bluetooth]==2026.12.3\nAV==19.0.0\n"
            "habluetooth==7.1.2\n",
        ),
    ],
)
def test_build_overrides(requirements: str, overrides: str) -> None:
    """Home Assistant sets the versions it pins, and leaves the other ones."""
    selected = environment.Environment(
        "2026.12.3",
        "3.14",
        "# Comment\nav==19.0.0\nnumpy==2.3.2\nhabluetooth==7.1.2\nmypy>=2\n",
        {"pytest-homeassistant": "==2026.12.3"},
    )
    assert environment.build_overrides(requirements, selected) == overrides


def test_build_overrides_without_home_assistant() -> None:
    """Tests that would not run on the selected version are refused."""
    with pytest.raises(HarnessError):
        environment.build_overrides(
            "pytest\n", environment.Environment("2026.12.3", "3.14", "", {})
        )


@pytest.mark.parametrize(
    ("name", "minimum", "version"),
    [
        ("stable", "2026.11", "2026.12.3"),
        ("minimum", "2026.9", "2026.11.0"),
        ("minimum", "2026.12.1", "2026.12.1"),
        ("minimum", "2027.1.0b2", "2027.1.0b2"),
    ],
)
def test_select_environment(
    integration: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    minimum: str,
    version: str,
) -> None:
    """Each environment holds the constraints of its own version."""
    write(integration / "hacs.json", homeassistant=minimum)
    (integration / "requirements_test.txt").write_text("pytest-homeassistant\n")
    pypi = '{"info": {"version": "2026.12.3"}}'
    python = f"https://raw.githubusercontent.com/home-assistant/core/{version}/.python-version"
    monkeypatch.setattr(
        home_assistant,
        "fetch",
        lambda url: (
            pypi if "pypi" in url else {python: "3.15.2\n"}.get(url, f"# {url}")
        ),
    )
    monkeypatch.setenv("GITHUB_OUTPUT", str(integration / "output"))
    arguments = ["select", name, "requirements_test.txt", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 0
    assert f"/{version}/" in (integration / "constraints.txt").read_text()
    overrides = (integration / "overrides.txt").read_text()
    assert overrides == f"pytest-homeassistant=={version}\n"
    assert (integration / "output").read_text() == "python=3.15\n"


def test_select_development(integration: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The development environment comes from the checkout, with its constraints."""
    (core := integration / "my core" / "homeassistant").mkdir(parents=True)
    (core / "package_constraints.txt").write_text("av==20.0.0\n")
    (core.parent / ".python-version").write_text("3.15\n")
    monkeypatch.setenv("GITHUB_OUTPUT", str(integration / "output"))
    (core.parent / "pyproject.toml").write_text('[project]\nversion = "2027.1.0.dev0"')
    (integration / "requirements_test.txt").write_text(
        "pytest-homeassistant[bluetooth]==2026.11.3\nav\n"
    )
    arguments = ["select", "development", "requirements_test.txt"]
    arguments += ["--source", "my core", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 0
    assert (integration / "constraints.txt").read_text() == "av==20.0.0\n"
    assert (integration / "output").read_text() == "python=3.15\n"
    source = core.parent.as_uri()
    assert "my%20core" in source
    assert set((integration / "overrides.txt").read_text().splitlines()) == {
        f"homeassistant @ {source}",
        f"pytest-homeassistant[bluetooth] @ {source}/packages/pytest-homeassistant",
        "av==20.0.0",
    }


def http_error(code: int) -> HTTPError:
    """Return the refusal of a server."""
    return HTTPError(URL, code, "Refused", Message(), None)


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Return the pauses between two requests, none being waited for."""
    durations: list[int] = []
    monkeypatch.setattr(home_assistant, "sleep", durations.append)
    return durations


@pytest.mark.parametrize(
    "failure",
    [http_error(503), http_error(429), URLError("reset"), IncompleteRead(b"")],
)
def test_fetch_retry(
    monkeypatch: pytest.MonkeyPatch, pauses: list[int], failure: Exception
) -> None:
    """A passing failure is followed by another request."""
    answers = Mock(side_effect=[failure, failure, BytesIO(b"text")])
    monkeypatch.setattr(home_assistant, "urlopen", answers)
    assert home_assistant.fetch(URL) == "text"
    assert pauses == [2, 10]


@pytest.mark.parametrize(
    ("answer", "requests"),
    [(http_error(503), 4), (http_error(404), 1), ([BytesIO(b"\xff")], 1)],
)
def test_fetch_failure(
    monkeypatch: pytest.MonkeyPatch, pauses: list[int], answer: Any, requests: int
) -> None:
    """A lasting failure stops the script, at once when no retry can help."""
    answers = Mock(side_effect=answer)
    monkeypatch.setattr(home_assistant, "urlopen", answers)
    with pytest.raises(HarnessError, match="Cannot read"):
        home_assistant.fetch(URL)
    assert answers.call_count == requests
    assert len(pauses) == requests - 1


@pytest.mark.parametrize("content", [None, "", "[project", "project = 1"])
def test_select_development_failure(
    integration: Path, monkeypatch: pytest.MonkeyPatch, content: str | None
) -> None:
    """A folder that does not hold Home Assistant fails the job."""
    if content is not None:
        (integration / "pyproject.toml").write_text(content)
    arguments = ["select", "development", "requirements_test.txt"]
    arguments += ["--source", ".", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 2


@pytest.mark.parametrize("answer", ["", "[]", '{"info": {"version": "../main"}}'])
def test_select_environment_failure(
    integration: Path, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    """An unreadable answer fails the job instead of testing another version."""
    monkeypatch.setattr(home_assistant, "fetch", lambda url: answer)
    arguments = ["select", "stable", "missing.txt", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 2
    assert not (integration / "overrides.txt").exists()


@pytest.mark.parametrize(
    ("value", "version"),
    [("2026.9", "2026.9.0"), ("2026.12.3", "2026.12.3"), ("2027.1.0b2", "2027.1.0b2")],
)
def test_core_version(value: str, version: str) -> None:
    """A version without patch designates the first release of the month."""
    assert home_assistant.core_version(value) == version


@pytest.mark.parametrize("value", ["None", "", "../../main", "2026.9.0/x", "2026.9\n"])
def test_core_version_invalid(value: str) -> None:
    """A version that would alter the address of the constraints is refused."""
    with pytest.raises(HarnessError):
        home_assistant.core_version(value)


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        '{"dependencies": [{"name": "a"}]}',
        '{"dependencies": [{"name": "a", "skip_reason": "unknown"}]}',
    ],
)
def test_parse_report_incomplete(content: str) -> None:
    """A report that does not cover every package never passes for a clean one."""
    with pytest.raises(HarnessError):
        audit.parse_report(content, frozenset())


@pytest.mark.parametrize(
    ("constraints", "vulnerabilities", "ignored", "code"),
    [
        ("", (), (), 0),
        ("", ("1",), (), 1),
        ("demo-package>=1", ("1",), (), 1),
        ("demo_package==1.0", ("1",), (), 0),
        ("", ("1",), ("1",), 0),
        ("", ("1",), ("CVE-1",), 0),
        ("", ("1", "2"), ("1",), 1),
    ],
)
def test_audit(
    integration: Path,
    monkeypatch: pytest.MonkeyPatch,
    constraints: str,
    vulnerabilities: tuple[str, ...],
    ignored: tuple[str, ...],
    code: int,
) -> None:
    """Only the vulnerabilities the integration can fix fail the audit."""
    summary = integration / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    pypi = '{"info": {"version": "2026.12.3"}}'
    monkeypatch.setattr(
        home_assistant,
        "fetch",
        lambda url: (
            pypi
            if "pypi" in url
            else "3.14.10\n"
            if url.endswith(".python-version")
            else constraints
        ),
    )
    monkeypatch.setattr(
        audit,
        "_run",
        lambda *command, accepted=(0,): (
            report(*vulnerabilities) if command[0] == "pip-audit" else ""
        ),
    )
    assert audit.audit(DOMAIN, frozenset(ignored)) == code
    assert "2026.9.0, 2026.12.3" in summary.read_text()


def test_audit_command_failure() -> None:
    """A command that fails or is missing stops the audit."""
    with pytest.raises(HarnessError):
        audit._run("false")
    with pytest.raises(HarnessError):
        audit._run("no-such-command")


def test_release(integration: Path) -> None:
    """The archive holds the sources at its root and is reproducible."""
    source = release.check_release(integration, DOMAIN, "v1.2.3")
    archives = [integration / name for name in ("a.zip", "b.zip")]
    for archive in archives:
        release.build_archive(source, archive)
    with ZipFile(archives[0]) as file:
        assert file.namelist() == [
            "__init__.py",
            "manifest.json",
            "translations/en.json",
        ]
    assert archives[0].read_bytes() == archives[1].read_bytes()


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "v1.2.4", "main", "v1.2.3;id"])
def test_release_wrong_tag(integration: Path, tag: str) -> None:
    """The tag has to be the version of the manifest."""
    with pytest.raises(release.ReleaseError):
        release.check_release(integration, DOMAIN, tag)


@pytest.mark.parametrize(
    "hacs", [{}, {"zip_release": True}, {"zip_release": True, "filename": "x.zip"}]
)
def test_release_wrong_hacs(integration: Path, hacs: dict[str, Any]) -> None:
    """HACS has to look for the archive that is published."""
    write(integration / "hacs.json", **hacs)
    with pytest.raises(release.ReleaseError):
        release.check_release(integration, DOMAIN, "v1.2.3")


def test_release_symlink(integration: Path) -> None:
    """A link could bring a file from outside the integration into the archive."""
    source = integration / "custom_components" / DOMAIN
    (source / "link").symlink_to("/etc/hostname")
    with pytest.raises(release.ReleaseError):
        release.build_archive(source, integration / "a.zip")


@pytest.mark.parametrize(
    "content", ["3.15", "3.15.0\n", "3.15.0rc1", "", "2.7.18", "<html>"]
)
def test_stable_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    """The version comes from the sources of Home Assistant, or the script fails."""
    pypi = '{"info": {"version": "2026.12.3"}}'
    monkeypatch.setattr(
        home_assistant, "fetch", lambda url: pypi if "pypi" in url else content
    )
    monkeypatch.setenv("GITHUB_OUTPUT", str(output := tmp_path / "output"))
    valid = content.startswith("3.15") and "rc" not in content
    assert stable_python.main() == (not valid)
    assert output.exists() is valid
    assert not valid or output.read_text() == "version=3.15\n"


COMMIT = "c" * 40
HEAD = "d" * 40
VALIDATE = ".github/workflows/validate.yml"
SECURITY = ".github/workflows/security.yml"


def run(path: str, event: str, conclusion: str | None, hour: int = 1) -> dict[str, Any]:
    """Return a run of a workflow as the API lists it, started at an hour of the day."""
    return {
        "path": path,
        "event": event,
        "status": "completed" if conclusion else "in_progress",
        "conclusion": conclusion,
        "run_started_at": f"2026-12-31T{hour:02}:00:00Z",
        "updated_at": (datetime.now(UTC) - timedelta(hours=hour)).isoformat(),
        "html_url": f"{URL}/{hour}",
    }


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    """Return the answers of the API: an up-to-date pull request, tested then merged."""
    for name, value in {
        "GITHUB_API_URL": URL,
        "GITHUB_OUTPUT": str(tmp_path / "output"),
        "GITHUB_REF_NAME": "main",
        "GITHUB_SHA": COMMIT,
        "GITHUB_WORKFLOW_REF": f"owner/demo/{VALIDATE}@refs/heads/main",
        "GH_REPO": "owner/demo",
        "GH_TOKEN": "token",
    }.items():
        monkeypatch.setenv(name, value)
    tree = {"tree": {"sha": "same"}}
    answers: dict[str, Any] = {
        f"commits/{COMMIT}/pulls": [
            {"merged_at": None, "merge_commit_sha": COMMIT, "head": {"sha": "other"}},
            {"merged_at": "now", "merge_commit_sha": COMMIT, "head": {"sha": HEAD}},
        ],
        f"commits/{COMMIT}": {"parents": [{"sha": "base"}], "commit": tree},
        f"commits/{HEAD}": {"parents": [], "commit": dict(tree)},
        f"compare/base...{HEAD}": {"behind_by": 0},
        "runs": [
            run(SECURITY, "pull_request", "failure", 3),
            run(VALIDATE, "pull_request", "success", 2),
            run(VALIDATE, "pull_request", "failure", 1),
        ],
    }

    def answer(url: str, headers: dict[str, str]) -> str:
        """Return the answer to a request, the runs being wrapped as the API does."""
        assert headers["Authorization"] == "Bearer token"
        path = url.removeprefix(f"{URL}/repos/owner/demo/")
        if not path.startswith("actions/runs?"):
            return json.dumps(answers[path])
        runs = answers["runs"]
        return json.dumps(
            {"workflow_runs": runs, "total_count": answers.get("total", len(runs))}
        )

    monkeypatch.setattr(github_api, "fetch", answer)
    return answers


def spares_tests(tmp_path: Path) -> bool:
    """Return whether the script spares the tests of the commit."""
    assert content.main() == 0
    return (tmp_path / "output").read_text() == "tested=true\n"


def test_same_content(
    api: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The content an up-to-date pull request has tested is not tested again."""
    assert spares_tests(tmp_path)
    assert f"{URL}/2" in capsys.readouterr().out


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({f"commits/{COMMIT}/pulls": []}, id="pushed-directly"),
        pytest.param({f"compare/base...{HEAD}": {"behind_by": 1}}, id="outdated"),
        pytest.param(
            {f"commits/{HEAD}": {"commit": {"tree": {"sha": "other"}}}},
            id="other-content",
        ),
        pytest.param(
            {
                f"commits/{COMMIT}": {
                    "parents": [{"sha": "base"}, {"sha": "second"}],
                    "commit": {"tree": {"sha": "same"}},
                }
            },
            id="merge-commit",
        ),
        pytest.param({"runs": []}, id="never-tested"),
        pytest.param(
            {"runs": [run(SECURITY, "pull_request", "success")]}, id="other-workflow"
        ),
        pytest.param(
            {
                "runs": [
                    run(VALIDATE, "pull_request", "success", 1),
                    run(VALIDATE, "pull_request", "failure", 2),
                ]
            },
            id="failed-since",
        ),
        pytest.param(
            {"runs": [run(VALIDATE, "pull_request", None)]}, id="still-running"
        ),
        pytest.param(
            {
                "runs": [
                    run(VALIDATE, "pull_request", "success")
                    | {"updated_at": "2026-01-01T00:00:00Z"}
                ]
            },
            id="too-old",
        ),
    ],
)
def test_content_to_test(
    api: dict[str, Any], tmp_path: Path, changes: dict[str, Any]
) -> None:
    """Any content without a recent success of its own is tested."""
    api.update(changes)
    assert not spares_tests(tmp_path)


@pytest.mark.parametrize(
    "changes", [{"total": 101}, {f"commits/{COMMIT}": {}}, {f"commits/{HEAD}": None}]
)
def test_content_unknown(
    api: dict[str, Any],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, Any],
) -> None:
    """The tests run, and the run tells why, when the API does not answer as expected."""
    api.update(changes)
    assert not spares_tests(tmp_path)
    assert capsys.readouterr().out.startswith("::warning::The tests run")


@pytest.mark.parametrize(
    ("runs", "errors"),
    [
        pytest.param(
            [(VALIDATE, "success", 1), (SECURITY, "success", 1)], [], id="passed"
        ),
        pytest.param(
            [(SECURITY, "success", 1)],
            [f"{VALIDATE} has not run on this commit"],
            id="never-validated",
        ),
        pytest.param(
            [(VALIDATE, None, 2), (SECURITY, "cancelled", 3)],
            [
                f"{SECURITY} ended with cancelled: {URL}/3",
                f"{VALIDATE} has not finished: {URL}/2",
            ],
            id="unfinished",
        ),
        pytest.param(
            [
                (VALIDATE, "success", 1),
                (SECURITY, "success", 1),
                (".github/workflows/own.yml", "failure", 4),
            ],
            [f".github/workflows/own.yml ended with failure: {URL}/4"],
            id="own-workflow",
        ),
    ],
)
def test_release_checks(
    api: dict[str, Any],
    capsys: pytest.CaptureFixture[str],
    runs: list[tuple[str, str | None, int]],
    errors: list[str],
) -> None:
    """A commit is released once every workflow its push started has passed."""
    api["runs"] = [
        run(path, "push", conclusion, hour) for path, conclusion, hour in runs
    ]
    assert check_commit.main() == bool(errors)
    assert capsys.readouterr().out.splitlines() == [
        f"::error::{error}" for error in errors
    ]


@pytest.mark.parametrize(
    ("event", "conclusion", "refused"),
    [
        pytest.param("schedule", "failure", True, id="nightly-failure"),
        pytest.param("workflow_dispatch", "success", False, id="manual-success"),
        pytest.param("pull_request", "failure", False, id="pull-request"),
    ],
)
def test_release_latest_run(
    api: dict[str, Any], event: str, conclusion: str, refused: bool
) -> None:
    """The latest run of the branch counts, whatever started it."""
    api["runs"] = [
        run(VALIDATE, event, conclusion, 2),
        run(VALIDATE, "push", "success", 1),
        run(SECURITY, "push", "success", 1),
        run(".github/workflows/nightly.yml", "schedule", "failure", 3),
    ]
    assert check_commit.main() == refused


def test_release_unknown(
    api: dict[str, Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing is released when the results are incomplete."""
    api["total"] = 101
    assert check_commit.main() == 1
    assert "The results of the workflows are unknown" in capsys.readouterr().out


def test_api_without_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing variable is named."""
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_API_URL", URL)
    monkeypatch.setenv("GH_REPO", "owner/demo")
    with pytest.raises(HarnessError, match="GH_TOKEN"):
        github_api.read("pulls")

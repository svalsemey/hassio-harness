"""Tests of the scripts run by the reusable workflows."""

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
import home_assistant
from home_assistant import HarnessError
import pytest
from requirement_names import package_name, pinned_versions
import select_environment as environment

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
        "# Comment\nav==19.0.0\nnumpy==2.3.2\nhabluetooth==7.1.2\nmypy>=2\n",
        {"pytest-homeassistant": "==2026.12.3"},
    )
    assert environment.build_overrides(requirements, selected) == overrides


def test_build_overrides_without_home_assistant() -> None:
    """Tests that would not run on the selected version are refused."""
    with pytest.raises(HarnessError):
        environment.build_overrides(
            "pytest\n", environment.Environment("2026.12.3", "", {})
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
    monkeypatch.setattr(
        home_assistant, "fetch", lambda url: pypi if "pypi" in url else f"# {url}"
    )
    arguments = ["select", name, "requirements_test.txt", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 0
    assert f"/{version}/" in (integration / "constraints.txt").read_text()
    overrides = (integration / "overrides.txt").read_text()
    assert overrides == f"pytest-homeassistant=={version}\n"


def test_select_development(integration: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The development environment comes from the checkout, with its constraints."""
    (core := integration / "my core" / "homeassistant").mkdir(parents=True)
    (core / "package_constraints.txt").write_text("av==20.0.0\n")
    (core.parent / "pyproject.toml").write_text('[project]\nversion = "2027.1.0.dev0"')
    (integration / "requirements_test.txt").write_text(
        "pytest-homeassistant[bluetooth]==2026.11.3\nav\n"
    )
    arguments = ["select", "development", "requirements_test.txt"]
    arguments += ["--source", "my core", "--output", str(integration)]
    monkeypatch.setattr("sys.argv", arguments)
    assert environment.main() == 0
    assert (integration / "constraints.txt").read_text() == "av==20.0.0\n"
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
        home_assistant, "fetch", lambda url: pypi if "pypi" in url else constraints
    )
    monkeypatch.setattr(
        audit,
        "_run",
        lambda *command, accepted=(0,): (
            report(*vulnerabilities) if command[0] == "pip-audit" else ""
        ),
    )
    assert audit.audit(DOMAIN, "3.14", frozenset(ignored)) == code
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

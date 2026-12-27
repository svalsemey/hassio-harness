"""Tests of the scripts run by the reusable workflows."""

import json
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import audit_requirements as audit
import build_release as release
from filter_constraints import filter_constraints
import pytest
from requirement_names import package_name, pinned_names

DOMAIN = "demo"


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


def test_pinned_names() -> None:
    """Only exact versions pin a package, whatever its comment or marker says."""
    lines = ["a==1", "b>=1", "c<2  # not ==2", 'd>=1; python_version == "3.14"']
    assert pinned_names(lines) == {"a"}


def test_filter_constraints() -> None:
    """The packages pinned by the requirements leave the constraints."""
    constraints = "# Comment\nav==19.0.0\nnumpy==2.3.2\nhabluetooth==7.1.2\n"
    assert (
        filter_constraints(constraints, "AV==19.0.2\nhabluetooth<10\n")
        == "# Comment\nnumpy==2.3.2\nhabluetooth==7.1.2\n"
    )


@pytest.mark.parametrize(
    ("value", "version"),
    [("2026.9", "2026.9.0"), ("2026.12.3", "2026.12.3"), ("2027.1.0b2", "2027.1.0b2")],
)
def test_core_version(value: str, version: str) -> None:
    """A version without patch designates the first release of the month."""
    assert audit.core_version(value) == version


@pytest.mark.parametrize("value", ["None", "", "../../main", "2026.9.0/x", "2026.9\n"])
def test_core_version_invalid(value: str) -> None:
    """A version that would alter the address of the constraints is refused."""
    with pytest.raises(audit.AuditError):
        audit.core_version(value)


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
    with pytest.raises(audit.AuditError):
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
        audit, "_fetch", lambda url: pypi if "pypi" in url else constraints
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
    with pytest.raises(audit.AuditError):
        audit._run("false")
    with pytest.raises(audit.AuditError):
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

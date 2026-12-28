"""Audit the runtime requirements of an integration for known vulnerabilities.

The requirements of the manifest are resolved with their transitive dependencies
under the package constraints of Home Assistant, as an installation does, for the
minimum version declared in hacs.json and for the latest stable one. Each version
is resolved twice: to the highest versions, which a new installation gets, and to
the lowest versions the manifest accepts, since Home Assistant keeps an installed
package as long as it satisfies the manifest.

A vulnerable package fails the audit, unless Home Assistant pins it: the
integration cannot change that version, so it is only reported.
"""

import argparse
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from typing import Any, Final

from home_assistant import (
    HarnessError,
    minimum_version,
    package_constraints,
    read_json,
    stable_version,
)
from requirement_names import package_name, pinned_versions

_RESOLUTIONS: Final = ("lowest-direct", "highest")


@dataclass(frozen=True, slots=True, order=True)
class Finding:
    """A known vulnerability of a resolved package."""

    package: str
    version: str
    vulnerability: str
    fixed_in: str
    held_by_core: bool


def parse_report(report: str, held: frozenset[str]) -> set[Finding]:
    """Return the findings of a JSON report of pip-audit."""
    try:
        dependencies: list[dict[str, Any]] = json.loads(report)["dependencies"]
        if skipped := [item["name"] for item in dependencies if "skip_reason" in item]:
            raise HarnessError(f"Packages not audited: {', '.join(skipped)}")
        return {
            Finding(
                package=item["name"],
                version=item["version"],
                vulnerability=" / ".join(
                    dict.fromkeys(
                        [
                            vulnerability["id"],
                            *(
                                alias
                                for alias in vulnerability["aliases"]
                                if alias.startswith("CVE-")
                            ),
                        ]
                    )
                ),
                fixed_in=", ".join(vulnerability["fix_versions"]) or "no fix",
                held_by_core=package_name(item["name"]) in held,
            )
            for item in dependencies
            for vulnerability in item["vulns"]
        }
    except (ValueError, KeyError, TypeError) as err:
        raise HarnessError(f"Unreadable pip-audit report: {err}") from err


def format_summary(findings: Iterable[Finding], versions: Sequence[str]) -> str:
    """Return the Markdown summary of an audit."""
    title = f"### Runtime dependencies on Home Assistant {', '.join(versions)}\n\n"
    if not (rows := sorted(findings)):
        return f"{title}No known vulnerability.\n"
    return (
        f"{title}| Package | Vulnerability | Fixed in | Status |\n| --- | --- | --- | --- |\n"
        + "".join(
            f"| {row.package} {row.version} | {row.vulnerability} | {row.fixed_in} | "
            f"{'pinned by Home Assistant' if row.held_by_core else '**to fix**'} |\n"
            for row in rows
        )
    )


def _run(*command: str, accepted: tuple[int, ...] = (0,)) -> str:
    """Return the output of a command."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as err:
        raise HarnessError(f"Cannot run {command[0]}: {err}") from err
    if result.returncode not in accepted:
        raise HarnessError(f"{command[0]} failed:\n{result.stderr.strip()}")
    return result.stdout


def _audit_version(
    requirements: Sequence[str], version: str, python_version: str
) -> set[Finding]:
    """Return the findings of the requirements on a Home Assistant version."""
    constraints = package_constraints(version)
    held = frozenset(pinned_versions(constraints.splitlines()))
    findings: set[Finding] = set()
    with TemporaryDirectory() as folder:
        (source := Path(folder, "requirements.in")).write_text("\n".join(requirements))
        (limits := Path(folder, "constraints.txt")).write_text(constraints)
        for resolution in _RESOLUTIONS:
            resolved = Path(folder, f"{resolution}.txt")
            _run(
                *("uv", "pip", "compile", str(source), "--output-file", str(resolved)),
                *("--constraint", str(limits), "--resolution", resolution),
                *("--python-version", python_version, "--no-annotate", "--quiet"),
            )
            # pip-audit exits with 1 when it finds vulnerabilities, and also when
            # it fails, in which case it writes no report.
            report = _run(
                *("pip-audit", "--requirement", str(resolved), "--no-deps"),
                *("--disable-pip", "--vulnerability-service", "osv"),
                *("--format", "json", "--progress-spinner", "off"),
                accepted=(0, 1),
            )
            findings |= parse_report(report, held)
    return findings


def audit(domain: str, python_version: str, ignored: frozenset[str]) -> int:
    """Audit an integration, write the summary and return the exit code."""
    manifest = read_json(Path("custom_components", domain, "manifest.json"))
    if not (requirements := manifest.get("requirements")):
        print("The integration has no runtime requirement.")
        return 0
    versions = tuple(dict.fromkeys((minimum_version(), stable_version())))
    findings = {
        finding
        for version in versions
        for finding in _audit_version(requirements, version, python_version)
        if ignored.isdisjoint(finding.vulnerability.split(" / "))
    }
    print(summary := format_summary(findings, versions))
    if path := os.environ.get("GITHUB_STEP_SUMMARY"):
        with Path(path).open("a", encoding="utf-8") as file:
            file.write(summary)
    return int(any(not finding.held_by_core for finding in findings))


def main() -> int:
    """Run the audit described by the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain")
    parser.add_argument("--python-version", default="3.14")
    parser.add_argument("--ignore", nargs="*", default=(), metavar="ID")
    arguments = parser.parse_args()
    try:
        return audit(
            arguments.domain, arguments.python_version, frozenset(arguments.ignore)
        )
    except HarnessError as err:
        print(f"::error::{str(err).replace(chr(10), '%0A')}")
        return 2


if __name__ == "__main__":
    sys.exit(main())

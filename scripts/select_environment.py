"""Select the Home Assistant version the tests of an integration run on.

The stable environment is the latest production release. The minimum one is the
version declared in hacs.json, or the first release of pytest-homeassistant when
that version is older. The development one is a checkout of Home Assistant.

Two files describe the environment: the package constraints of that version, and
the overrides that make the test requirements follow it, whatever they pin. The
step also outputs the Python that version runs on, for the environment to come.
"""

import argparse
from collections.abc import Callable, Mapping
import os
from pathlib import Path
import re
import sys
import tomllib
from typing import Final, NamedTuple

from home_assistant import (
    PYTHON_FILE,
    HarnessError,
    minimum_version,
    package_constraints,
    python_series,
    python_version,
    stable_version,
)
from requirement_names import package_name, pinned_versions

_TEST_PACKAGE: Final = "pytest-homeassistant"
_FIRST_RELEASE: Final = "2026.11.0"
_REQUIREMENT: Final = re.compile(r"[A-Za-z0-9._-]+\s*(?:\[[^\]]*\])?")


def _release(version: str) -> tuple[int, ...]:
    """Return the sortable numbers of a version, without its beta suffix."""
    return tuple(int(part) for part in version.partition("b")[0].split("."))


class Environment(NamedTuple):
    """A Home Assistant version, its Python, package constraints and packages."""

    version: str
    python: str
    constraints: str
    references: Mapping[str, str]


def _published(version: str) -> Environment:
    """Return the environment of a published version."""
    return Environment(
        version,
        python_version(version),
        package_constraints(version),
        {_TEST_PACKAGE: f"=={version}"},
    )


def _development(source: Path) -> Environment:
    """Return the environment of a checkout of Home Assistant."""
    try:
        project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))
        version = str(project["project"]["version"])
    except (tomllib.TOMLDecodeError, KeyError, TypeError) as err:
        raise HarnessError(f"{source} does not hold Home Assistant: {err}") from err
    return Environment(
        version,
        python_series((source / PYTHON_FILE).read_text(encoding="utf-8")),
        (source / "homeassistant/package_constraints.txt").read_text(encoding="utf-8"),
        {
            _TEST_PACKAGE: f" @ {(source / 'packages' / _TEST_PACKAGE).as_uri()}",
            "homeassistant": f" @ {source.as_uri()}",
        },
    )


_ENVIRONMENTS: Final[Mapping[str, Callable[[Path], Environment]]] = {
    "minimum": lambda _: _published(
        max(minimum_version(), _FIRST_RELEASE, key=_release)
    ),
    "stable": lambda _: _published(stable_version(_TEST_PACKAGE)),
    "development": _development,
}


def build_overrides(requirements: str, environment: Environment) -> str:
    """Return the requirements held by Home Assistant, at the versions it sets."""
    held = {
        name: f"=={version}"
        for name, version in pinned_versions(
            environment.constraints.splitlines()
        ).items()
    } | dict(environment.references)
    lines = {
        name: f"{match[0]}{held[name]}\n"
        for line in requirements.splitlines()
        if (name := package_name(line)) in held
        and name is not None
        and (match := _REQUIREMENT.match(line.strip()))
    }
    if _TEST_PACKAGE not in lines:
        raise HarnessError(f"The test requirements do not hold {_TEST_PACKAGE}")
    # The packages that come from a checkout are not named by the requirements.
    return "".join(
        (
            {name: f"{name}{held[name]}\n" for name in environment.references} | lines
        ).values()
    )


def main() -> int:
    """Write the files of the environment named on the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=_ENVIRONMENTS)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path(".core"),
        help="checkout of Home Assistant, for the development environment",
    )
    arguments = parser.parse_args()
    try:
        environment = _ENVIRONMENTS[arguments.environment](arguments.source.resolve())
        overrides = build_overrides(
            arguments.requirements.read_text(encoding="utf-8"), environment
        )
        (arguments.output / "constraints.txt").write_text(
            environment.constraints, encoding="utf-8"
        )
        (arguments.output / "overrides.txt").write_text(overrides, encoding="utf-8")
        if path := os.environ.get("GITHUB_OUTPUT"):
            with Path(path).open("a", encoding="utf-8") as file:
                file.write(f"python={environment.python}\n")
    except (HarnessError, OSError, UnicodeDecodeError) as err:
        print(f"::error::{err}")
        return 2
    print(
        f"::notice::Tests on Home Assistant {environment.version} "
        f"({arguments.environment}), Python {environment.python}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

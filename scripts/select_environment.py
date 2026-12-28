"""Select the Home Assistant version the tests of an integration run on.

The stable environment is the latest production release. The minimum one is the
version declared in hacs.json, or the first release of pytest-homeassistant when
that version is older.

Two files describe the environment: the package constraints of that version, and
the overrides that make the test requirements follow it, whatever they pin.
"""

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path
import re
import sys
from typing import Final

from home_assistant import (
    HarnessError,
    minimum_version,
    package_constraints,
    stable_version,
)
from requirement_names import package_name, pinned_versions

_TEST_PACKAGE: Final = "pytest-homeassistant"
_FIRST_RELEASE: Final = "2026.11.0"
_REQUIREMENT: Final = re.compile(r"[A-Za-z0-9._-]+\s*(?:\[[^\]]*\])?")


def _release(version: str) -> tuple[int, ...]:
    """Return the sortable numbers of a version, without its beta suffix."""
    return tuple(int(part) for part in version.partition("b")[0].split("."))


_VERSIONS: Final[Mapping[str, Callable[[], str]]] = {
    "minimum": lambda: max(minimum_version(), _FIRST_RELEASE, key=_release),
    "stable": lambda: stable_version(_TEST_PACKAGE),
}


def build_overrides(requirements: str, constraints: str, version: str) -> str:
    """Return the requirements held by Home Assistant, at the versions it sets."""
    held = pinned_versions(constraints.splitlines()) | {_TEST_PACKAGE: version}
    lines = {
        name: f"{match[0]}=={held[name]}\n"
        for line in requirements.splitlines()
        if (name := package_name(line)) in held
        and name is not None
        and (match := _REQUIREMENT.match(line.strip()))
    }
    if _TEST_PACKAGE not in lines:
        raise HarnessError(f"The test requirements do not hold {_TEST_PACKAGE}")
    return "".join(lines.values())


def main() -> int:
    """Write the files of the environment named on the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("environment", choices=_VERSIONS)
    parser.add_argument("requirements", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    try:
        version = _VERSIONS[arguments.environment]()
        constraints = package_constraints(version)
        overrides = build_overrides(
            arguments.requirements.read_text(encoding="utf-8"), constraints, version
        )
        (arguments.output / "constraints.txt").write_text(constraints, encoding="utf-8")
        (arguments.output / "overrides.txt").write_text(overrides, encoding="utf-8")
    except (HarnessError, OSError, UnicodeDecodeError) as err:
        print(f"::error::{err}")
        return 2
    print(f"::notice::Tests on Home Assistant {version} ({arguments.environment})")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Print the package constraints of the installed Home Assistant for the tests.

The packages pinned by the test requirements are left out, so that a repository
can test another version than the one Home Assistant pins, for example when that
one was yanked.
"""

import argparse
from importlib.resources import files
from pathlib import Path

from requirement_names import package_name, pinned_names


def filter_constraints(constraints: str, requirements: str) -> str:
    """Return the constraints without the packages the requirements pin."""
    pinned = pinned_names(requirements.splitlines())
    return "".join(
        line
        for line in constraints.splitlines(keepends=True)
        if package_name(line) not in pinned
    )


def main() -> None:
    """Filter the constraints of the Home Assistant found in the environment."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("requirements", type=Path)
    requirements: Path = parser.parse_args().requirements
    constraints = files("homeassistant").joinpath("package_constraints.txt")
    print(
        filter_constraints(
            constraints.read_text(encoding="utf-8"),
            requirements.read_text(encoding="utf-8"),
        ),
        end="",
    )


if __name__ == "__main__":
    main()

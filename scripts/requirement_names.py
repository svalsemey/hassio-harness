"""Names of the packages found in requirement and constraint files."""

from collections.abc import Iterable
import re
from typing import Final

_PINNED: Final = re.compile(r"===?")
_NAME: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")


def package_name(line: str) -> str | None:
    """Return the normalized package name of a requirement line, if it has one."""
    if (match := _NAME.match(line.strip())) is None:
        return None
    return re.sub(r"[-_.]+", "-", match[0]).lower()


def pinned_names(lines: Iterable[str]) -> frozenset[str]:
    """Return the names of the packages held at an exact version."""
    return frozenset(
        name
        for line in lines
        if (name := package_name(line)) is not None
        and _PINNED.search(line.split("#")[0].split(";")[0])
    )

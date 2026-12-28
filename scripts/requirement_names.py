"""Packages found in requirement and constraint files."""

from collections.abc import Iterable
import re
from typing import Final

_PINNED: Final = re.compile(r"===?\s*([^\s,;#]+)")
_NAME: Final = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?")


def package_name(line: str) -> str | None:
    """Return the normalized package name of a requirement line, if it has one."""
    if (match := _NAME.match(line.strip())) is None:
        return None
    return re.sub(r"[-_.]+", "-", match[0]).lower()


def pinned_versions(lines: Iterable[str]) -> dict[str, str]:
    """Return the versions of the packages held at an exact one, by name."""
    return {
        name: match[1]
        for line in lines
        if (name := package_name(line)) is not None
        and (match := _PINNED.search(line.split("#")[0].split(";")[0]))
    }

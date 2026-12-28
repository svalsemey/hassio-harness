"""Versions and package constraints published by Home Assistant."""

import json
from pathlib import Path
import re
from typing import Any, Final
from urllib.request import urlopen

_CONSTRAINTS_URL: Final = (
    "https://raw.githubusercontent.com/home-assistant/core/"
    "{version}/homeassistant/package_constraints.txt"
)
_PYPI_URL: Final = "https://pypi.org/pypi/{package}/json"
_TIMEOUT_S: Final = 30
_VERSION: Final = re.compile(r"\d{4}\.\d{1,2}(?:\.\d+(?:b\d+)?)?")


class HarnessError(Exception):
    """A script of the harness could not run to its end."""


def core_version(value: str) -> str:
    """Return the release tag of a Home Assistant version, 2026.9 being 2026.9.0."""
    if _VERSION.fullmatch(value) is None:
        raise HarnessError(f"Invalid Home Assistant version: {value!r}")
    return value if value.count(".") == 2 else f"{value}.0"


def fetch(url: str) -> str:
    """Return the text served at an HTTPS address."""
    try:
        # Every address is built from the HTTPS constants of this module.
        with urlopen(url, timeout=_TIMEOUT_S) as response:  # nosec B310
            return str(response.read().decode("utf-8"))
    except (OSError, UnicodeDecodeError) as err:
        raise HarnessError(f"Cannot read {url}: {err}") from err


def read_json(path: Path) -> dict[str, Any]:
    """Return the object stored in a JSON file."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise HarnessError(f"Cannot read {path}: {err}") from err
    if not isinstance(content, dict):
        raise HarnessError(f"{path} does not hold an object")
    return content


def minimum_version() -> str:
    """Return the minimum version supported by the integration."""
    return core_version(str(read_json(Path("hacs.json")).get("homeassistant")))


def stable_version(package: str = "homeassistant") -> str:
    """Return the latest stable version of a package released with Home Assistant."""
    try:
        version = json.loads(fetch(_PYPI_URL.format(package=package)))["info"][
            "version"
        ]
    except (ValueError, KeyError, TypeError) as err:
        raise HarnessError(f"Unreadable PyPI answer for {package}: {err}") from err
    return core_version(str(version))


def package_constraints(version: str) -> str:
    """Return the package constraints of a Home Assistant version."""
    return fetch(_CONSTRAINTS_URL.format(version=core_version(version)))

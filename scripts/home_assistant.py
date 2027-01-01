"""Versions and package constraints published by Home Assistant."""

from collections.abc import Mapping
from http import HTTPStatus
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
from time import sleep
from typing import Any, Final
from urllib.error import HTTPError
from urllib.request import Request, urlopen

_SOURCE_URL: Final = (
    "https://raw.githubusercontent.com/home-assistant/core/{version}/{path}"
)
_CONSTRAINTS_PATH: Final = "homeassistant/package_constraints.txt"
# File of the sources of Home Assistant that names the Python it runs on.
PYTHON_FILE: Final = ".python-version"
_PYPI_URL: Final = "https://pypi.org/pypi/{package}/json"
_PYTHON: Final = re.compile(r"(3\.\d+)(?:\.\d+)?\s*")
_RETRY_DELAYS_S: Final = (2, 10, 30)
_TIMEOUT_S: Final = 30
_VERSION: Final = re.compile(r"\d{4}\.\d{1,2}(?:\.\d+(?:b\d+)?)?")


class HarnessError(Exception):
    """A script of the harness could not run to its end."""


def core_version(value: str) -> str:
    """Return the release tag of a Home Assistant version, 2026.9 being 2026.9.0."""
    if _VERSION.fullmatch(value) is None:
        raise HarnessError(f"Invalid Home Assistant version: {value!r}")
    return value if value.count(".") == 2 else f"{value}.0"


def _is_transient(err: Exception) -> bool:
    """Return whether the same request can succeed later."""
    if isinstance(err, HTTPError):
        return err.code == HTTPStatus.TOO_MANY_REQUESTS or err.code >= 500
    return isinstance(err, (HTTPException, OSError))


def fetch(url: str, headers: Mapping[str, str] = {}) -> str:
    """Return the text served at an HTTPS address, despite a passing failure."""
    delays = iter(_RETRY_DELAYS_S)
    while True:
        try:
            # Every address is an HTTPS one, from a constant or from GitHub.
            request = Request(url, headers=dict(headers))  # nosec B310
            with urlopen(request, timeout=_TIMEOUT_S) as response:  # nosec B310
                return str(response.read().decode("utf-8"))
        except (HTTPException, OSError, UnicodeDecodeError) as err:
            if not _is_transient(err) or (delay := next(delays, None)) is None:
                raise HarnessError(f"Cannot read {url}: {err}") from err
            print(f"Retry in {delay} s, cannot read {url}: {err}", file=sys.stderr)
        sleep(delay)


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
    return fetch(
        _SOURCE_URL.format(version=core_version(version), path=_CONSTRAINTS_PATH)
    )


def python_series(content: str) -> str:
    """Return the Python series of a version file, 3.14.10 being 3.14."""
    if (match := _PYTHON.fullmatch(content)) is None:
        raise HarnessError(f"Invalid Python version: {content!r}")
    return match[1]


def python_version(version: str) -> str:
    """Return the Python series a Home Assistant version runs on."""
    return python_series(
        fetch(_SOURCE_URL.format(version=core_version(version), path=PYTHON_FILE))
    )

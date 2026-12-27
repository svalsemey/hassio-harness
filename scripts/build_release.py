"""Check the versions of an integration and build its HACS release archive.

The archive holds the files of the integration at its root, as HACS expects from
a repository with zip_release. Its content only depends on the sources, so that
two builds of a tag give the same archive.
"""

import argparse
import json
from pathlib import Path
import re
import sys
from typing import Any, Final
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

_TAG: Final = re.compile(r"v(\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?)")
_REQUIRED: Final = ("__init__.py", "manifest.json")


class ReleaseError(Exception):
    """The integration cannot be released."""


def _read_json(path: Path) -> dict[str, Any]:
    """Return the object stored in a JSON file."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as err:
        raise ReleaseError(f"Cannot read {path}: {err}") from err
    if not isinstance(content, dict):
        raise ReleaseError(f"{path} does not hold an object")
    return content


def check_release(root: Path, domain: str, tag: str) -> Path:
    """Return the folder of the integration once its versions match the tag."""
    if (match := _TAG.fullmatch(tag)) is None:
        raise ReleaseError(f"Invalid tag {tag!r}, expected vX.Y.Z or vX.Y.Z-suffix")
    source = root / "custom_components" / domain
    if missing := [name for name in _REQUIRED if not (source / name).is_file()]:
        raise ReleaseError(f"Missing from {source}: {', '.join(missing)}")
    if (version := _read_json(source / "manifest.json").get("version")) != match[1]:
        raise ReleaseError(f"manifest.json holds version {version}, the tag {match[1]}")
    hacs = _read_json(root / "hacs.json")
    expected = {"zip_release": True, "filename": f"{domain}.zip"}
    if wrong := [key for key, value in expected.items() if hacs.get(key) != value]:
        raise ReleaseError(
            f"hacs.json needs {', '.join(f'{key}: {expected[key]}' for key in wrong)}"
        )
    return source


def build_archive(source: Path, archive: Path) -> None:
    """Write the files of the integration at the root of an archive."""
    archive.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(archive, "w", ZIP_DEFLATED) as file:
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise ReleaseError(f"{path} is a symbolic link")
            if path.is_dir() or "__pycache__" in path.parts:
                continue
            info = ZipInfo(path.relative_to(source).as_posix())
            info.compress_type = ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            file.writestr(info, path.read_bytes())


def main() -> int:
    """Build the archive described by the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("domain")
    parser.add_argument("tag")
    parser.add_argument("--output", type=Path, default=Path("dist"))
    arguments = parser.parse_args()
    try:
        source = check_release(Path(), arguments.domain, arguments.tag)
        build_archive(source, arguments.output / f"{arguments.domain}.zip")
    except ReleaseError as err:
        print(f"::error::{err}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

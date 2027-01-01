"""Write the Python version of the latest stable Home Assistant.

The tools that read the code of an integration run on it, as they have to know
the syntax this version allows.
"""

import os
from pathlib import Path
import sys

from home_assistant import HarnessError, python_version, stable_version


def main() -> int:
    """Output the version for the next steps of the job."""
    try:
        version = python_version(stable_version())
    except HarnessError as err:
        print(f"::error::{err}")
        return 1
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        file.write(f"version={version}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

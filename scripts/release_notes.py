"""Validate the release tag and extract the matching changelog entry."""

import re
import sys
import tomllib
from pathlib import Path


def release_notes(tag: str, root: Path) -> str:
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = project["version"]
    if tag != f"v{version}":
        raise ValueError(f"Expected tag v{version}, got {tag}")
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    heading = rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$"
    entries = list(re.finditer(heading, changelog, re.M))
    if len(entries) != 1:
        raise ValueError(f"Expected one dated changelog entry for {tag}")
    body = re.split(r"^## |^\[[^\n]+\]: ", changelog[entries[0].end() :], maxsplit=1, flags=re.M)[0]
    if not body.strip():
        raise ValueError(f"Empty changelog entry for {tag}")
    return body.strip().replace(
        "](README.md#", f"]({project['urls']['Repository']}/blob/{tag}/README.md#"
    )


if __name__ == "__main__":
    print(release_notes(sys.argv[1], Path(__file__).resolve().parents[1]))

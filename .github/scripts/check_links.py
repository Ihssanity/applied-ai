"""Fail when a Markdown file links to a repository path that does not exist.

Web links and in-page anchors are not checked, so this needs no network.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote

LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.MULTILINE | re.DOTALL)


def broken_links(document: Path, root: Path) -> list[str]:
    text = FENCE.sub("", document.read_text(encoding="utf-8"))
    broken = []
    for target in LINK.findall(text):
        if target.startswith("#") or re.match(r"^[a-z][a-z0-9+.-]*:", target):
            continue
        path = (document.parent / unquote(target.split("#")[0])).resolve()
        if not path.exists() or not path.is_relative_to(root):
            broken.append(target)
    return broken


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.md"],
        cwd=root,
        capture_output=True,
        check=True,
    ).stdout.decode("utf-8")
    failures = [
        f"{name}: broken link {target}"
        for name in listed.split("\0")
        if name
        for target in broken_links(root / name, root)
    ]
    print("\n".join(failures) or "All relative Markdown links resolve.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())

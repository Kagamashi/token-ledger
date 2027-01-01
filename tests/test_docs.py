"""The repository is published without its old issues and pull requests, so no document may link to
them, and every relative Markdown link must point at a file that is there."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = [
    path
    for folder in (".", "docs", "infra", "queries", ".github")
    for path in (ROOT.glob("*.md") if folder == "." else (ROOT / folder).rglob("*.md"))
]
OLD_ISSUE = re.compile(r"token-ledger/(issues|pull)\b|\.\./(issues|pull)/|(?<![\w&/])#\d+\b")


def _problems(path: Path, text: str) -> list[str]:
    found = [match[0] for match in OLD_ISSUE.finditer(text)]
    for target in re.findall(r"\]\(\s*<?([^)\s>]+)|^\[[^\]]+\]:\s*(\S+)", text, re.MULTILINE):
        link = "".join(target)
        if re.match(r"https?://|mailto:|#", link):
            continue
        file = (path.parent / link.split("#")[0]).resolve()
        if not (file.is_relative_to(ROOT) and file.exists()):
            found.append(link)
    return found


@pytest.mark.parametrize("path", DOCUMENTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_links_work_in_the_public_copy(path):
    assert _problems(path, path.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "text",
    [
        "[#1](../../issues/1)",
        "https://github.com/someone/token-ledger/issues/1",
        "<https://github.com/someone/token-ledger/pull/12>",
        "see #7",
        "[a](missing.md)",
        '[a](missing.md "title")',
        "[a]: missing.md",
        "[a](../outside.md)",
    ],
)
def test_the_check_sees(text):
    assert _problems(ROOT / "README.md", text)

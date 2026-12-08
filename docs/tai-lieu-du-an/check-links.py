#!/usr/bin/env python3
"""Check relative Markdown links and GitHub-style heading anchors in this doc set."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]
DOCS = Path(__file__).resolve().parent
FILES = [ROOT / "README.md", ROOT / "docs/user-guide/huong-dan-nguoi-moi.md"]
FILES.extend(sorted(DOCS.rglob("*.md")))
LINK = re.compile(r"!?\[[^\]]*\]\((<[^>]+>|[^)]+)\)")
ATX = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
SETEXT = re.compile(r"^\s{0,3}(=+|-+)\s*$")


def source_lines(path: Path) -> list[str]:
    lines: list[str] = []
    fenced = False
    marker = ""
    for line in path.read_text(encoding="utf-8").splitlines():
        fence = re.match(r"^\s{0,3}(```+|~~~+)", line)
        if fence:
            char = fence.group(1)[0]
            if not fenced:
                fenced, marker = True, char
            elif marker == char:
                fenced = False
            continue
        if not fenced:
            lines.append(line)
    return lines


def slug(text: str) -> str:
    text = re.sub(r"!\[([^]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("`", "").replace("*", "")
    text = re.sub(r"(?<!\w)_(?=\w)|(?<=\w)_(?!\w)", "", text)
    text = text.lower()
    text = re.sub(r"[^\w -]", "", text, flags=re.UNICODE)
    return re.sub(r"-+", "-", re.sub(r"\s+", "-", text).strip("-"))


def heading_slugs(path: Path) -> set[str]:
    lines = source_lines(path)
    headings: list[str] = []
    for index, line in enumerate(lines):
        match = ATX.match(line)
        if match:
            headings.append(match.group(1))
        elif index + 1 < len(lines) and SETEXT.match(lines[index + 1]) and line.strip():
            headings.append(line.strip())
    result: set[str] = set()
    counts: dict[str, int] = {}
    for heading in headings:
        base = slug(heading)
        count = counts.get(base, 0)
        result.add(base if count == 0 else f"{base}-{count}")
        counts[base] = count + 1
    return result


def check() -> list[str]:
    errors: list[str] = []
    for source in FILES:
        for line_number, line in enumerate(source_lines(source), 1):
            for match in LINK.finditer(line):
                raw = match.group(1).strip()
                if raw.startswith("<") and raw.endswith(">"):
                    raw = raw[1:-1]
                raw = raw.split(maxsplit=1)[0] if raw else ""
                parsed = urlsplit(raw)
                if parsed.scheme or parsed.netloc:
                    continue
                target = source.parent / unquote(parsed.path) if parsed.path else source
                if target.is_dir():
                    target = target / "README.md"
                if not target.exists():
                    errors.append(f"{source.relative_to(ROOT)}:{line_number}: missing {parsed.path or '.'}")
                    continue
                if parsed.fragment and target.is_file() and target.suffix.lower() in {".md", ".markdown"}:
                    expected = unquote(parsed.fragment)
                    if expected not in heading_slugs(target):
                        errors.append(
                            f"{source.relative_to(ROOT)}:{line_number}: missing anchor "
                            f"#{expected} in {target.relative_to(ROOT)}"
                        )
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mermaid",
        action="store_true",
        help="parse every Mermaid block with @mermaid-js/mermaid-cli",
    )
    args = parser.parse_args()
    issues = check()
    if issues:
        print("\n".join(issues), file=sys.stderr)
        raise SystemExit(1)
    print(f"Checked relative links and heading anchors in {len(FILES)} Markdown files.")
    if args.mermaid:
        blocks = [
            (path, block)
            for path in sorted(DOCS.rglob("*.md"))
            for block in re.findall(r"(?ms)^```mermaid\s*\n(.*?)^```", path.read_text(encoding="utf-8"))
        ]
        if not blocks:
            print("No Mermaid blocks found.")
            raise SystemExit(0)
        with tempfile.TemporaryDirectory(prefix="quanttrading-mermaid-") as directory:
            work = Path(directory)
            for index, (source, block) in enumerate(blocks, 1):
                diagram = work / f"{index}.mmd"
                output = work / f"{index}.svg"
                diagram.write_text(block, encoding="utf-8")
                result = subprocess.run(
                    [
                        "npx", "-y", "@mermaid-js/mermaid-cli",
                        "-i", str(diagram), "-o", str(output),
                    ],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if result.returncode:
                    print(
                        f"Mermaid parse failed for {source.relative_to(ROOT)} block {index}:\n"
                        f"{result.stderr or result.stdout}",
                        file=sys.stderr,
                    )
                    raise SystemExit(result.returncode)
        print(f"Parsed {len(blocks)} Mermaid blocks with @mermaid-js/mermaid-cli.")

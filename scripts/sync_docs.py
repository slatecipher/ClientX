"""Copy each sample in docs_src/ into the code block that shows it in the docs.

GitHub and PyPI show Markdown as it is, with no way to include a file, so each
page holds a copy of its samples. A comment naming the file goes right before
the block that shows it:

    <!-- docs_src/requests/overview.py -->
    ```python
    ...the file's contents...
    ```

A YAML file, such as an OpenAPI spec, goes in a ``yaml`` block the same way.
The generator, ``packages/clientx-generate/``, keeps its own guide and samples
the same way: a page's markers name files in its own package's ``docs_src/``.

Run it with ``make docs`` after changing a sample. ``test/test_docs.py`` fails
while a block differs from its file.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GENERATE = ROOT / "packages" / "clientx-generate"

# Every page with samples, and the folder its docs_src/ is in: ClientX's guide,
# README and llms.txt, then the generator's guide.
PAGES = {
    **dict.fromkeys([*sorted((ROOT / "docs").glob("*.md")), ROOT / "README.md", ROOT / "llms.txt"], ROOT),
    **dict.fromkeys(sorted((GENERATE / "docs").glob("*.md")), GENERATE),
}

MARKER = re.compile(r"<!-- (?P<path>docs_src/\S+\.(?P<suffix>py|yaml)) -->")
FENCES = {"py": "```python", "yaml": "```yaml"}


def synced(page: Path) -> str:
    """Return a page's text with each marked block replaced by its file.

    Raises:
        ValueError: If a marker isn't followed by a ``python`` block, or names
            a file that doesn't exist.
    """
    lines = page.read_text().splitlines()
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        out.append(line)
        index += 1
        marker = MARKER.fullmatch(line)
        if marker is None:
            continue
        sample = PAGES[page] / marker["path"]
        fence = FENCES[marker["suffix"]]
        if index == len(lines) or lines[index] != fence or not sample.is_file():
            raise ValueError(
                f"{page.name}:{index}: {line} must name a file in docs_src/ and come right before a {fence} block."
            )
        out.append(lines[index])
        index += 1
        while index < len(lines) and lines[index] != "```":
            index += 1
        out += [*sample.read_text().splitlines(), "```"]
        index += 1
    return "\n".join(out) + "\n"


def shown_samples() -> set[Path]:
    """Return the docs_src files the pages show."""
    return {root / match["path"] for page, root in PAGES.items() for match in MARKER.finditer(page.read_text())}


def main() -> None:
    """Rewrite each page whose blocks differ from their files."""
    for page in PAGES:
        text = synced(page)
        if text != page.read_text():
            page.write_text(text)
            print(f"Updated {page.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

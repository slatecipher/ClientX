"""Write llms-full.txt: llms.txt, then the full text of each page it links.

llms.txt is the short index for AI assistants: the rules, an example, and a
link to each page. llms-full.txt holds the pages themselves, for a model that
reads all the docs in one fetch. Its pages are the ones in docs/ that llms.txt
links under its Docs and Examples headings, in that order, so llms.txt is the
one list of them.

- **Each page** starts with a line naming its URL on GitHub.
- **Links between pages** become absolute, as llms.txt's are.
- **HTML comments,** such as the `docs_src/` and `api:` markers, are left
  out.
"""

import posixpath
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "llms.txt"
FULL = ROOT / "llms-full.txt"
BASE = "https://github.com/slatecipher/ClientX/blob/mainline/"

# A comment on a line of its own, such as a sample's `<!-- docs_src/... -->`.
COMMENT = re.compile(r"^<!--.*?-->\n", re.MULTILINE)
LINK = re.compile(r"\]\((?P<target>[^)\s]+)\)")


def pages(index: str) -> list[Path]:
    """Return the pages in docs/ that llms.txt lists, in its order."""
    listed = index[index.index("\n## Docs\n") : index.index("\n## Optional\n")]
    names = re.findall(rf"\]\({re.escape(BASE)}(docs/[\w-]+\.md)\)", listed)
    return [ROOT / name for name in dict.fromkeys(names)]


def generated() -> str:
    """Return llms-full.txt as llms.txt and the pages it lists make it."""
    index = INDEX.read_text()
    parts = [without_comments(index)]
    for page in pages(index):
        name = page.relative_to(ROOT).as_posix()
        parts.append(f"---\n\nSource: {BASE}{name}\n\n{absolute_links(without_comments(page.read_text()), name)}")
    return "\n\n".join(part.strip("\n") for part in parts) + "\n"


def without_comments(text: str) -> str:
    """Leave out the comments on lines of their own, and the gaps they leave."""
    return re.sub(r"\n{3,}", "\n\n", COMMENT.sub("", text))


def absolute_links(text: str, name: str) -> str:
    """Make each link to a page of the repo absolute, as llms.txt's are.

    `name` is the page's path from the root, such as `docs/requests.md`, which
    a link such as `configuration.md#retries` or `#send` is relative to.
    """

    def absolute(match: re.Match[str]) -> str:
        target = match["target"]
        if target.startswith("#"):
            return f"]({BASE}{name}{target})"
        path, hash_, anchor = target.partition("#")
        if "://" in path or not path.endswith(".md"):
            # A URL already, or no link at all, such as `items[0](x)` in code.
            return match[0]
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), path))
        return f"]({BASE}{resolved}{hash_}{anchor})"

    return LINK.sub(absolute, text)


def main() -> None:
    """Rewrite llms-full.txt if it differs from what llms.txt's pages make."""
    text = generated()
    if not FULL.exists() or FULL.read_text() != text:
        FULL.write_text(text)
        print(f"Updated {FULL.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

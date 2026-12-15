"""Compare ``clientx generate``'s output on real specs with a base commit's.

A change to the generator can't be judged by small test specs alone. This
generates large public specs, each as a module and as a package, with the
working tree and with a base commit (``mainline`` unless ``--base`` names
another), and reports what changed. A refactor should leave every output
identical, and a fix change only what it means to. It then checks the working
tree's output: every client loads, with all its resources, sync and async, and
each package passes strict pyright.

The specs are pinned to a tag and checked against a hash, except
api.weather.gov's, which has no versions: its first download is kept until
``--refresh``. ``--spec PATH`` adds a local spec, such as one from a device
you own. Downloads and output go in ``.cache/regress-generate/``.

Run it with ``make regress-generate`` before merging a change to the
generator. It takes a few minutes, and the network the first time, so CI
doesn't run it.
"""

import argparse
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess  # noqa: S404 - runs git, the generator and pyright
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache" / "regress-generate"
GENERATOR = Path("packages/clientx-generate/src")

# Name -> (URL, SHA-256, or None for a spec without versions).
SPECS: dict[str, tuple[str, str | None]] = {
    "github": (
        "https://raw.githubusercontent.com/github/rest-api-description/v2.1.0/descriptions/api.github.com/api.github.com.json",
        "b138e9cdcf4ac29a23fea1f6579d2840668a5f3d41fe7f160b263bec590d2e3f",
    ),
    "stripe": (
        "https://raw.githubusercontent.com/stripe/openapi/v2604/openapi/spec3.json",
        "7cff4cc46d0654101a36a3302f7544640f5f73e4f3cad6f264f0e23c19fa1776",
    ),
    "nws": ("https://api.weather.gov/openapi.json", None),
}

# Imports a generated client and loads every resource, as its first call would.
LOAD = """
import importlib, sys
sys.path.insert(0, sys.argv[1])
from clientx import AsyncClientX, ClientX
from clientx.lazy import load_lazy_resources
module = importlib.import_module(sys.argv[2])
for value in list(vars(module).values()):
    if isinstance(value, type) and issubclass(value, (ClientX, AsyncClientX)) and value not in (ClientX, AsyncClientX):
        load_lazy_resources(value)
"""
NUMBERED = re.compile(r"^class \w*\d\(", re.MULTILINE)


def fetch(name: str, *, url: str, digest: str | None, refresh: bool) -> Path:
    """Return a spec's cached path, downloading it if needed.

    Raise ``SystemExit`` if a pinned spec's hash doesn't match.
    """
    path = CACHE / "specs" / f"{name}.json"
    if not path.exists() or (refresh and digest is None):
        path.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(url, headers={"User-Agent": "clientx-regress-generate"})  # noqa: S310 - our URLs
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310 - our URLs
            path.write_bytes(response.read())
    if digest is not None and hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"{name}: the download at {url} doesn't match its pinned hash")
    return path


def generate(source: Path, *, spec: Path, output: Path) -> str:
    """Generate ``spec`` with the generator in ``source``; return its stderr."""
    env = {**os.environ, "PYTHONPATH": str(source)}
    code = "import sys; from clientx_generate._cli import generate; generate(sys.argv[1:])"
    command = [sys.executable, "-c", code, str(spec), "-o", str(output)]
    result = subprocess.run(command, env=env, capture_output=True, text=True, check=False)  # noqa: S603 - our command
    if result.returncode != 0:
        return f"failed: {result.stderr.strip().splitlines()[-1]}"
    return result.stderr


class Job(NamedTuple):
    """One run of the generator: base or head, its source, a spec, an output."""

    side: str
    source: Path
    spec: Path
    output: Path

    def run(self) -> str:
        """Generate; return the generator's stderr."""
        return generate(self.source, spec=self.spec, output=self.output)


def files(output: Path) -> dict[str, str]:
    """Return each generated file's text, by its path within ``output``."""
    if output.is_file():
        return {output.name: output.read_text()}
    return {str(path.relative_to(output)): path.read_text() for path in sorted(output.rglob("*.py"))}


def compare(base: Path, *, head: Path, show: bool) -> str:
    """Return how ``head`` differs from ``base``; print the diff if ``show``."""
    old, new = files(base), files(head)
    changed, added, removed = 0, 0, 0
    for name in sorted(old.keys() | new.keys()):
        if old.get(name) == new.get(name):
            continue
        changed += 1
        diff = list(difflib.unified_diff(old.get(name, "").splitlines(), new.get(name, "").splitlines(), name, name))
        added += sum(1 for line in diff if line.startswith("+") and not line.startswith("+++"))
        removed += sum(1 for line in diff if line.startswith("-") and not line.startswith("---"))
        if show:
            print("\n".join(diff))
    return f"{changed} files, +{added} -{removed}" if changed else "identical"


def check(output: Path) -> tuple[str, str, int]:
    """Return whether ``output`` loads, its pyright errors, numbered names."""
    load = [sys.executable, "-c", LOAD, str(output.parent), output.stem]
    result = subprocess.run(load, capture_output=True, text=True, check=False)  # noqa: S603 - our command
    loads = "ok" if result.returncode == 0 else result.stderr.strip().splitlines()[-1][:60]
    errors = "-"
    if output.is_dir() and (pyright := shutil.which("pyright")):
        (output.parent / "pyrightconfig.json").write_text(json.dumps({"typeCheckingMode": "strict"}))
        command = [pyright, "--pythonpath", sys.executable, output.name]
        run = subprocess.run(command, cwd=output.parent, capture_output=True, text=True, check=False)  # noqa: S603 - our command
        errors = re.findall(r"(\d+) errors?", run.stdout)[-1] if "error" in run.stdout else "?"
    numbered = sum(len(NUMBERED.findall(text)) for text in files(output).values())
    return loads, errors, numbered


def main() -> None:
    """Generate, compare and check every spec."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--base", default="mainline", help="the commit to compare with (default: mainline)")
    parser.add_argument("--show", action="store_true", help="print the diff of each changed file")
    parser.add_argument("--refresh", action="store_true", help="download the specs without versions again")
    parser.add_argument("--spec", type=Path, action="append", default=[], help="a local spec to add")
    args = parser.parse_args()
    specs = {name: fetch(name, url=url, digest=digest, refresh=args.refresh) for name, (url, digest) in SPECS.items()}
    specs |= {path.stem: path.resolve() for path in args.spec}
    out = CACHE / "out"
    shutil.rmtree(out, ignore_errors=True)
    with tempfile.TemporaryDirectory() as worktree:
        add = ["git", "worktree", "add", "--detach", worktree, args.base]
        subprocess.run(add, cwd=ROOT, check=True, capture_output=True)  # noqa: S603, S607 - git
        try:
            if not (Path(worktree) / GENERATOR).is_dir():
                raise SystemExit(f"{args.base} has no {GENERATOR}")
            jobs = [
                Job(side, source, spec, out / side / f"{name}{suffix}")
                for side, source in (("base", Path(worktree) / GENERATOR), ("head", ROOT / GENERATOR))
                for name, spec in specs.items()
                for suffix in (".py", "")
            ]
            with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
                stderr = list(pool.map(Job.run, jobs))
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", worktree], cwd=ROOT, check=False)  # noqa: S603, S607 - git
    warnings = {(job.side, job.output.name): text for job, text in zip(jobs, stderr, strict=True)}
    print(f"{'spec':10} {'output':8} {'vs ' + args.base:22} {'loads':6} {'pyright':8} {'warnings':9} numbered")
    for name in specs:
        for output in (f"{name}.py", name):
            head = out / "head" / output
            kind = "module" if output.endswith(".py") else "package"
            if warnings[("head", output)].startswith("failed"):
                print(f"{name:10} {kind:8} {warnings[('head', output)]}")
                continue
            diff = compare(out / "base" / output, head=head, show=args.show)
            loads, errors, numbered = check(head)
            lines = sum(1 for line in warnings[("head", output)].splitlines() if line.startswith("warning:"))
            print(f"{name:10} {kind:8} {diff:22} {loads:6} {errors:8} {lines:<9} {numbered}")


if __name__ == "__main__":
    main()

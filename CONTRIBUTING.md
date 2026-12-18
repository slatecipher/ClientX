# Contributing to ClientX

Thanks for your interest in ClientX. It's a personal project maintained in spare time, so replies to issues and pull requests may take a while.

## Issues

- **Bugs:** include a minimal example that reproduces the problem, what you expected to happen, and your versions of Python, `clientx`, `httpx2` and `pydantic`.
- **Features:** describe the use case first, then the solution you have in mind.

For anything bigger than a small fix, please open an issue to discuss it before you start on a pull request.

To report a security vulnerability, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Development setup

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). Fork the repository, clone your fork, and run:

```bash
uv sync --all-groups --reinstall-package clientx
make check   # lint, type check, and tests
```

uv installs the package in editable mode, so your changes to `src/` take effect right away. Its metadata, such as the version `clientx.__version__` reports, is read from the installation: after changing `pyproject.toml`, run the `uv sync` command again.

Other useful commands:

```bash
make lint                                       # format and auto-fix with ruff, then make docs
make typecheck                                  # pyright (strict on src/, docs_src/ and scripts/), and pyright and mypy on the typing contract
make docs                                       # copy the samples in docs_src/ into the docs
uv run pytest test/test_paths.py::test_name     # run a single test
```

When you change code:

- New code in `src/` needs complete type annotations. Pyright checks `src/` in strict mode.
- `test/test_typing.py` checks that decorated endpoints keep their signatures for type checkers, under both pyright and mypy. Update it if you change the decorators or other public signatures, and mark each call that must be rejected for both checkers: `# type: ignore[code]  # pyright: ignore[rule]`.
- Add tests for new behavior and for bug fixes. `make test` prints a coverage report.
- In tests that send requests, take the `mock_transport` fixture from `test/conftest.py` as a parameter: it records what's sent and answers without a network. pytest runs in its recommended `importlib` import mode, where test modules can't import helper modules, so share test helpers as fixtures in `conftest.py`. It also runs in strict mode: an unregistered marker or a duplicate parametrize ID is an error.
- Ruff formats and lints the code with a 120-character line limit, and checks that docstrings and comments wrap at 80 (W505). `make lint` fixes most issues for you, but not W505: rewrap those lines yourself.
- Write docstrings by the rules in [Docstrings](#docstrings), and pages in `docs/` and the README by [Writing docs](#writing-docs).
- Log only on the `clientx` logger, `logging.getLogger("clientx")`, so users configure one name: never `__name__`, which would expose private module names. Log at `INFO` what the user configured and ClientX did as expected, such as a retry, and at `WARNING` only what the user should act on that doesn't also raise. Never log a URL's query or credentials, or header values, which can hold secrets.
- The code samples in the docs live in `docs_src/`, one module per sample, so ruff and pyright check them like any other code, and `test/test_docs.py` runs each one up to its first request. A page shows a copy of each sample, after a comment naming its file, such as `<!-- docs_src/requests/overview.py -->`. Edit the file, not the copy, then run `make docs`, which `make lint` and `make check` run too: the tests fail while a copy is out of date, or while a ```` ```python ```` block has no file. Fence a block that's deliberately incomplete as ```` ```python no-check ````.

## Docstrings

Docstrings follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings), kept short: don't restate what the signature, type hints and names already say. Ruff checks the layout with its `D` rules and the Google convention.

- **When to write one:**
  - Public modules, classes, and complex functions: always.
  - Simple public functions: a one-line docstring only (`"""Do X."""`). Leave out `Args:`, `Returns:` and `Raises:` when the signature and type hints make them obvious.
  - Private helpers (`_helper`): none, unless the logic is non-obvious or tricky, or has side effects.
  - Standard dunder methods (`__str__`, `__repr__`, `__eq__`): none. Document `__init__` only if it takes non-trivial arguments or has setup side effects. Ruff's D105 and D107 are off for this.
  - Test functions (`test_*`): none. The name says what the test checks.
- **No bloat:**
  - Don't repeat type hints: no `(int)` or `(str)` in `Args:` or `Returns:`.
  - No filler, such as `user_id: The user ID.` If every parameter is self-explanatory, leave out `Args:`. Ruff's D417 wants every parameter once there's an `Args:` section, so when only one needs explaining, explain it in the description instead.
  - Use the description for why, edge cases, units (seconds or milliseconds), mutations, and exceptions callers must handle.
- **Format:**
  - Use triple double quotes, and wrap lines at 80 characters, though code wraps at 120. Ruff's W505 checks this, for comments too.
  - Start with a one-line imperative summary that ends with a period, such as `"""Fetch active users."""`, and follow it with a blank line if more follows. The summary fits on one line.
  - Write section headers exactly as `Args:`, `Returns:`, `Yields:`, `Raises:` and `Attributes:`. Indent their content 4 spaces, with a hanging indent for wrapped lines.
  - Leave out `Returns:` for a function that returns `None`.
  - Mark code with single backticks, as in `` `name` ``. It's Markdown, which a model reads as meant; reStructuredText's double backticks reach it raw.
  - A private helper that checks something names its exception in the summary, such as `` """Raise `DefinitionError` if there's no return annotation.""" ``, rather than in a `Raises:` section.

## Writing docs

The guide in `docs/` follows the shape of [httpx2's docs](https://github.com/pydantic/httpx2/tree/main/docs): short sections, each a task with an example. [Retries](docs/configuration.md#retries) follows every rule below, so compare a draft with it.

### Pages

- A guide page shows the common case of each task. Every option, limit and detail of how it works goes in the [API reference](docs/reference.md), which the page links to.
- The README shows each feature once, in a few lines, and links to its page.

### Sections

- Name a section for the reader's task, such as "Retrying a `POST`", not for the option, `allowed_methods`.
- Open with one sentence that says when you'd want it and what to use, then show the example.
- Give each variation its own sentence and example, under its own heading if it's a task of its own.
- Keep a section to about 100 words of prose. A longer one usually holds two tasks.
- Put edge cases last, in a GitHub alert (`> [!NOTE]` or `> [!TIP]`), or move them to the reference.

### Sentences and lists

- Write one fact per sentence, and one point per bullet. Most sentences fit in 15 words.
- Give the reason in a clause, not a paragraph: "The server never saw the request, so any method is retried."
- Open a bullet that names a case with the case in bold, then explain it.
- Put a list of names, such as errors, methods or options, in a sub-bullet under its point, never in parentheses or mid-sentence:

  ```markdown
  - **It couldn't connect.** The server never saw the request, so any method is retried.
    - Errors: `ConnectError`, `ConnectTimeout`.
  ```

- Recommend with the reason and the trade-off, rather than "Don't ...". Keep hard rules for what fails, such as what raises `DefinitionError`.
- Write "ClientX", not "we": "What ClientX doesn't support".

### Samples

- Show each example as a sample in `docs_src/`, which the tests run (see [Development setup](#development-setup)).
- Keep a sample to what its section shows. Give a variation its own small sample, rather than a comment in a larger one.

## Pull requests

- Keep each pull request to one change, on a branch named `<type>/<short-description>`, for example `fix/stream-close`.
- In the description, say what changed and why, and how you tested it. If the pull request resolves an issue, add `Closes #N`.
- For changes users will notice, add an entry under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md), and update [README.md](README.md), the guide in [docs/](docs/), and [llms.txt](llms.txt) if they describe the behavior.
- CI must pass: lint, type check, tests on Python 3.12 to 3.15 and on the lowest supported dependency versions, and a build of the package.
- Pull requests are squash-merged, so each one becomes a single commit on `mainline`. That commit's subject comes from the pull request title, or from the commit subject when there is only one commit. Use the format below for both.

## Commit messages

A subject line, a blank line, then a bullet list of the changes. Put any note, such as "No behavior changes", as the last bullet.

```
<type>: <Summary in the imperative, capitalized, no period>

- First change
- Second change
- Note
```

For example:

```
fix: Always release the connection for streamed responses

- Close the response when a stream decoder's iterator finishes, fails,
  or is abandoned.
- Also close it if the decoder raises before returning an iterator.
- No change for endpoints that don't stream.
```

| Type | Use for | Label |
|---|---|---|
| `feat` | New features and public API | `enhancement` |
| `fix` | Bug fixes | `bug` |
| `docs` | Documentation only | `documentation` |
| `refactor` | Internal changes with no change in behavior | `refactor` |
| `ci` | GitHub Actions workflows and Dependabot configuration | `ci` |
| `chore` | Packaging, tooling, and dependency updates | `maintenance` |

The maintainer applies the labels. Two more labels mark special cases:

- `breaking change`: the change can break code that uses ClientX. Say so in the pull request description and in the changelog entry.
- `release`: preparing or publishing a release.

Issues also get one priority label, from most to least urgent:

- `critical priority`: broken or unsafe for users. Fix it and release right away.
- `high priority`: do next.
- `medium priority`: planned, after the high-priority work.
- `low priority`: worth doing, but not soon.

Dependabot's update pull requests get the `dependencies` label automatically.

## Releasing (maintainer)

`.github/workflows/release.yml` publishes to PyPI with Trusted Publishing, so no API tokens are stored.

1. On an up-to-date `mainline` with a clean working tree, run `make release-pr`. It needs the `gh` CLI, logged in. It works out the next version from `## [Unreleased]` in `CHANGELOG.md`, by the rules in [Versions](#versions), and renames that section to `## [X.Y.Z] - YYYY-MM-DD`. It sets `version` in `pyproject.toml` with the latest uv, which relocks, then commits on `chore/release-X.Y.Z`, pushes, and opens the release pull request. Last, it creates a draft GitHub release, `vX.Y.Z`, with the version's changelog section as its notes. To choose the version yourself, run `make release-pr VERSION=X.Y.Z`.
2. Review the pull request and merge it. If you change the changelog in it, update the draft's notes: `uv run python scripts/release.py notes X.Y.Z | gh release edit vX.Y.Z --notes-file -`.
3. Optional dry run: `gh workflow run release.yml` builds `mainline` and publishes it to TestPyPI only.
4. Right after merging, publish the draft release, on GitHub or with `gh release edit vX.Y.Z --draft=false`. That tags `vX.Y.Z` on `mainline` and starts the Release workflow, which checks that the tag matches the project version, builds and smoke-tests the package, publishes it to TestPyPI, and waits for your approval on the `pypi` environment before it publishes to PyPI.

### Versions

ClientX follows [Semantic Versioning](https://semver.org/). Before 1.0:

- A release with only fixes is a patch, such as 0.2.0 to 0.2.1.
- A release with a new feature or a breaking change is a minor version, such as 0.2.1 to 0.3.0. Label breaking changes `breaking change` and call them out in the changelog.
- Choose the version when releasing, from everything under `## [Unreleased]`, not in each pull request. `make release-pr` applies these rules: a patch if `[Unreleased]` has only `Fixed` or `Security` sections, and a minor version otherwise.
- Documentation changes don't need a release: the guide in `docs/` is read on GitHub. PyPI shows the README from the last release, so a README change reaches PyPI with the next one. Release a patch for it only if the PyPI page is wrong in a way that can't wait.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).

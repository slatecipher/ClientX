# Contributing to ClientX

Thanks for your interest in ClientX. It's a personal project maintained in spare time, so replies to issues and pull requests may take a while.

## Issues

- **Bugs:** include a minimal example that reproduces the problem, and what you expected to happen. Give your versions of:
  - Python, `clientx`, `httpx2` and `pydantic`.
- **Features:** describe the use case first, then the solution you have in mind.

For anything bigger than a small fix, please open an issue to discuss it before you start on a pull request.

To report a security vulnerability, follow [SECURITY.md](SECURITY.md) instead of opening a public issue.

## Development setup

You need Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). Fork the repository, clone your fork, and run:

```bash
uv sync --all-groups --reinstall-package clientx
make check   # lint, type check, and tests
```

uv installs the package in editable mode, so your changes to `src/` take effect right away. After changing `pyproject.toml`, run the `uv sync` command again: the package's metadata, such as `clientx.__version__`, is read from the installation.

Other useful commands:

```bash
make lint                                     # format and fix with ruff, then make docs
make typecheck                                # pyright, and mypy on the typing contract
make typecheck-tests                          # pyright on the tests
make test                                     # the tests, with a coverage report
make docs                                     # copy the samples into the docs, and fill the API reference
uv run pytest test/test_paths.py::test_name   # one test
```

## Changing code

Write docstrings by [Docstrings](#docstrings), and pages in `docs/` and the README by [Writing docs](#writing-docs).

### Types

- New code in `src/` needs complete type annotations. Pyright checks `src/`, `docs_src/` and `scripts/` in strict mode.
- `test/test_typing.py` checks, under pyright and mypy, that endpoints keep their signatures for type checkers. Update it when you change the decorators or another public signature.
- Mark each call it must reject once for each checker:

  ```python
  api.list_users(page="2")  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
  ```

### Tests

- Add a test for each new behavior and each bug fix. `make test` prints a coverage report, and CI fails under 95%.
- In a test that sends requests, take the `mock_transport` fixture from `test/conftest.py`. It records what's sent and answers without a network.
- Share test helpers as fixtures in `conftest.py`. pytest runs in `importlib` import mode, where test modules can't import each other.
- pytest also runs in strict mode, so these are errors:
  - An unregistered marker.
  - A duplicate parametrize ID.

### Formatting

- Ruff formats and lints the code, and `make lint` fixes most issues.
- Code wraps at 120 characters.
- Docstrings and comments wrap at 80, which Ruff checks as W505. `make lint` doesn't fix these: rewrap them yourself.

### Logging

- Log only on the `clientx` logger, `logging.getLogger("clientx")`, so users configure one name. `__name__` would expose private module names.
- Pick the level by what happened:
  - `INFO`: what the user configured and ClientX did as expected, such as a retry.
  - `WARNING`: what the user should act on, when it doesn't also raise.
- Never log what can hold secrets:
  - A URL's query, credentials, and header values.

## Docstrings

Docstrings follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html#38-comments-and-docstrings), kept short. Leave out what the signature, type hints and names already say. Ruff checks the layout with its `D` rules and the Google convention.

### When to write one

- **Public modules, classes and complex functions:** always.
- **Names in the [API reference](docs/reference.md):** always, with every argument in `Args:` and every attribute in `Attributes:`. The page shows the docstring, so it follows [Sentences and lists](#sentences-and-lists) too:
  - Keep each entry to a sentence or two: what it is, and its default.
  - Give each way it fails its own `Raises:` entry, rather than a sentence in an argument.
- **Simple public functions:** one line only, such as `"""Do X."""`. Leave out `Args:`, `Returns:` and `Raises:` when the signature makes them obvious.
- **Private helpers, such as `_helper`:** none, unless the logic is tricky or has side effects.
- **Standard dunder methods, such as `__str__`, `__repr__` and `__eq__`:** none. Ruff's D105 is off for this.
- **`__init__`:** only when it takes non-trivial arguments or has side effects. Ruff's D107 is off for this.
- **Test functions:** none. The name says what the test checks.

### Keeping it short

- Don't repeat type hints, such as `(int)` or `(str)`, in `Args:` or `Returns:`.
- Leave out filler, such as `user_id: The user ID.`
- Leave out `Args:` when every parameter is self-explanatory, except on a name in the API reference. When only one needs explaining, do it in the description: Ruff's D417 wants every parameter once there's an `Args:` section.
- Use the description for:
  - Why, and edge cases.
  - Units, such as seconds or milliseconds.
  - Mutations, and exceptions callers must handle.

### Format

- Use triple double quotes.
- Wrap lines at 80 characters, though code wraps at 120. Ruff's W505 checks this, for comments too.
- Start with a one-line imperative summary that ends with a period, such as `"""Fetch active users."""`. If more follows, put a blank line after it.
- Write section headers exactly as below. Indent their content 4 spaces, with a hanging indent for wrapped lines.
  - `Args:`, `Returns:`, `Yields:`, `Raises:`, `Attributes:`.
- Leave out `Returns:` for a function that returns `None`.
- Leave out links to pages. Editors show docstrings too, where a link to `resources.md` goes nowhere, so the API reference puts them after the docstring.
- Mark code with single backticks, as in `` `name` ``. That's Markdown, which a model reads as meant; reStructuredText's double backticks reach it raw.
- A private helper that checks something names its exception in the summary, not in `Raises:`:
  - `` """Raise `DefinitionError` if there's no return annotation.""" ``

## Writing docs

The guide in `docs/` follows the shape of [httpx2's docs](https://github.com/pydantic/httpx2/tree/main/docs): short sections, each a task with an example. [Retries](docs/configuration.md#retries) follows every rule below, so compare a draft with it.

### Pages

- A guide page shows the common case of each task. Every option, limit and detail of how it works goes in the [API reference](docs/reference.md), which the page links to.
- The API reference is written by hand, except each block between `<!-- api: clientx.Name -->` and `<!-- /api -->`. `make docs` writes those from the docstrings, so change the docstring, not the block.
- Generate only what a docstring says well: signatures, and a short entry for each argument, attribute and error. Write comparisons, tasks and edge cases on the page, by the rules below.
- The README shows each feature once, in a few lines, and links to its page.
- `llms.txt` links every page in `docs/`, but the guide's index. `make docs` joins it and those pages into `llms-full.txt`, so add a new page to `llms.txt`, and don't edit `llms-full.txt`.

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
- Keep inline code to a name or a short value, such as `Json()` or `tags=new`. Put a declaration, a call or an error message in a block after the sentence that introduces it.

### Samples

- Write each example as a module in `docs_src/<page>/<name>.py`. Ruff and pyright check it like other code, and `test/test_docs.py` runs it up to its first request.
- A page shows a copy of the sample after a comment that names its file:

  ```markdown
  <!-- docs_src/requests/overview.py -->
  ```

- Edit the file, not the copy, then run `make docs`. `make lint` and `make check` run it too.
- The tests fail while:
  - A copy is out of date.
  - A ```` ```python ```` block has no file.
- Fence a block that's deliberately incomplete as ```` ```python no-check ````.
- Keep a sample to what its section shows. Give a variation its own small sample, rather than a comment in a larger one.
- Show what a call sends as the call, then an ```` ```http ```` block. Give the request line, the headers the section is about, a blank line, and the JSON body indented two spaces:

  ````markdown
  ```python no-check
  api.contain("contain", ["host-1", "host-2"])
  ```

  ```http
  POST /devices/actions?action_name=contain

  {
    "ids": [
      "host-1",
      "host-2"
    ]
  }
  ```
  ````

- Keep a body with one key inline, such as `{"bio":"Hi"}`, and a shape with `...`, such as `{"ids": [...]}`.
- The tests don't run a ```` ```python no-check ```` fragment, so check what it sends against a mock transport before you write it down.

## Pull requests

- Keep each pull request to one change, on a branch named `<type>/<short-description>`, such as `fix/stream-close`.
- In the description, say what changed, why, and how you tested it. If it resolves an issue, add `Closes #N`.
- For a change users will notice, add an entry under `## [Unreleased]` in [CHANGELOG.md](CHANGELOG.md). Update these too, where they describe the behavior:
  - [README.md](README.md), the guide in [docs/](docs/), and [llms.txt](llms.txt).
- CI must pass:
  - Lint and type check.
  - Tests on Python 3.12 to 3.15, and on the lowest supported dependency versions.
  - A build of the package.
- Pull requests are squash-merged, each into one commit on `mainline`. Its subject is the pull request's title, or the commit's subject if there's only one commit, so write both in the format below.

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

## Labels

The maintainer applies the labels, each type's from the table above. Two more mark special cases:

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

1. On an up-to-date `mainline` with a clean working tree, run `make release-pr`. It needs the `gh` CLI, logged in. It:
   - Works out the next version from `## [Unreleased]` in `CHANGELOG.md`, by the rules in [Versions](#versions).
   - Renames that section to `## [X.Y.Z] - YYYY-MM-DD`.
   - Sets `version` in `pyproject.toml` with the latest uv, which relocks.
   - Commits on `chore/release-X.Y.Z`, pushes, and opens the release pull request.
   - Creates a draft GitHub release, `vX.Y.Z`, with the version's changelog section as its notes.

   To choose the version yourself, run `make release-pr VERSION=X.Y.Z`.
2. Review the pull request and merge it. If you change the changelog in it, update the draft's notes:

   ```bash
   uv run python scripts/release.py notes X.Y.Z | gh release edit vX.Y.Z --notes-file -
   ```

3. Optional dry run: `gh workflow run release.yml` builds `mainline` and publishes it to TestPyPI only.
4. Right after merging, publish the draft release, on GitHub or with `gh release edit vX.Y.Z --draft=false`. That tags `vX.Y.Z` on `mainline` and starts the Release workflow, which:
   - Checks that the tag matches the project version.
   - Builds and smoke-tests the package.
   - Publishes it to TestPyPI.
   - Waits for your approval on the `pypi` environment, then publishes it to PyPI.

### Versions

ClientX follows [Semantic Versioning](https://semver.org/). Before 1.0:

- **A patch** has only fixes, such as 0.2.0 to 0.2.1.
- **A minor version** has a new feature or a breaking change, such as 0.2.1 to 0.3.0. Label breaking changes `breaking change`, and call them out in the changelog.
- **Choose the version when releasing,** from everything under `## [Unreleased]`, not in each pull request. `make release-pr` makes it a patch if `[Unreleased]` has only `Fixed` or `Security` sections, and a minor version otherwise.
- **Docs changes** don't need a release: the guide in `docs/` is read on GitHub.
- **A README change** reaches PyPI with the next release, since PyPI shows the README from the last one. Release a patch for it only if the PyPI page is wrong in a way that can't wait.

## License

By contributing, you agree that your contributions are licensed under the [MIT License](LICENSE).

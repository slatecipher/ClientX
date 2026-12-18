# CLAUDE.md

## Project

ClientX turns typed method declarations into HTTP API clients, the way FastAPI turns them into server endpoints. An endpoint is a method with an empty body and a verb decorator, such as `@method.get("/users/{user_id}")`. Python 3.12+, on [httpx2](https://github.com/pydantic/httpx2) and [Pydantic v2](https://github.com/pydantic/pydantic). Pre-1.0.

## Commands

```bash
uv sync --all-groups --reinstall-package clientx   # install; rerun after changing pyproject.toml (the version comes from metadata)
make check            # lint + typecheck + test
make lint             # ruff format + ruff check --fix on src, test, docs_src and scripts, then make docs
make typecheck        # pyright on src, docs_src and scripts (strict) and test/test_typing.py, then mypy on test/test_typing.py; gates CI
make typecheck-tests  # pyright on test/; advisory in CI
make docs             # copy the samples into the pages, fill docs/reference.md from the docstrings, write llms-full.txt
make test-ci          # pytest with the 95% coverage gate CI uses (make test: without the gate)
make release-pr       # maintainer: open the release PR and its draft release (CONTRIBUTING.md's Releasing)
uv run pytest test/test_paths.py                       # one file
uv run pytest test/test_paths.py::test_name --no-cov   # one test, without coverage
```

- Pyright's strict mode wants explicit types on empty containers and on dataclass default factories.

## Architecture

Every check that can run before a call runs when the class is defined, so a mistake raises `DefinitionError` when its module is imported. Don't add call-time work that could be done there.

An endpoint goes through three stages:

- **Decoration** (`_method.py`): the verb's decorator reads the signature (`_signature.py`) and builds an `Endpoint` (`_endpoint.py`), which checks what doesn't need the final path.
- **Class creation** (`_client.py`, `_class_setup.py`): `__init_subclass__` checks the class, claims its endpoints, and joins a resource's prefix, tags and headers onto them. Then `Endpoint.set_up_request_plan()` builds the request model, checks it, and routes each argument.
- **Call** (the wrappers in `_method.py`): the request model validates the arguments, and `_builder.py` builds the request by the routes. The client sends it, raises for a 4xx or 5xx, and decodes the response (`_decoding.py`).

Each module's docstring holds its rules. Read it before changing the module:

| Module | Its rules |
|---|---|
| `_request_model.py` | The request model, one pydantic model per endpoint, and how it validates a call |
| `_request_rules.py` | What's checked on the model's fields when the class is defined, one `if` per rule |
| `_request_schema.py` | Each field's serialization schema, which the rules and the routes both read |
| `_request_routes.py` | Where each field goes in the request |
| `_builder.py` | How a validated call becomes the request; it never reads annotations or `Send` |
| `_decoding.py` | How the return annotation decides decoding |
| `_headers.py` | The one check and merge for fixed headers on a client, a resource or a decorator |
| `_tools.py` | How endpoints become tools for a model; nothing there depends on an AI library |
| `_lazy.py` | Lazy mounts, which the class-creation checks skip until they load |

Rules that span modules:

- `ClientX` is an `httpx2.Client`, so an endpoint or a mounted resource can't take one of its names, such as `get`, `send` or `headers`.
- For the same reason, ClientX keeps its own state in `__clientx_*__` dunders. Those names are free on a resource.
- `def` endpoints go on `ClientX` and `Resource`, and `async def` ones on `AsyncClientX` and `AsyncResource`. A resource mounts only on its own kind.
- Prefixes are absolute: they don't add up through nesting.
- `_types.py` is the only module that imports httpx2's private modules or touches a client's private attributes.
- The decorator protocols in `_method.py` let one overload match each kind of class. Read their docstrings before changing a decorator, and update `test/test_typing.py`.
- ClientX percent-encodes path values, `.` and `..` segments included. Never pre-encode them in tests or docs.

## Tests

- Tests go through the public API, one file per feature, such as `test_paths.py`. Internals are tested directly only where that's simpler, as in `test_signature.py`.
- The `mock_transport` fixture serves async clients too. Async tests use anyio: `@pytest.mark.anyio`.
- A streamed response body must be an iterator: a `bytes` body is read at once.
- `make typecheck` checks `test/test_typing.py` on its own, so it keeps its own transport instead of the fixtures.
- Pyright ignores `# type: ignore` (`enableTypeIgnoreComments = false`). Elsewhere in `test/`, suppress an error with `# pyright: ignore[rule]`.

## Docs

- `README.md` is the PyPI page, so its links into `docs/` are absolute GitHub URLs. The pages link to each other relatively.
- `llms.txt` is a short index for AI assistants: detail goes in `docs/`. Keep its rules' numbers: the clientx-sdk skill cites them.
- `scripts/api_reference.py`'s docstring says how each kind of name shows in `docs/reference.md`. Its signatures are fenced ```` ```py ````, which the samples test doesn't claim.
- Snippets use `from clientx import method` and `@method.get(...)`. They put `clientx` imports in the third-party block, next to `httpx2` and `pydantic`.
- Snippets send credentials only through httpx2's `auth=`. Link to httpx2's docs rather than restating them.

## Conventions and releasing

@CONTRIBUTING.md is the source of truth for commit messages, branch names, pull request descriptions, labels, docstrings, and the release steps. Follow it for every commit and pull request, its Docstrings section for every docstring you write or change, and its Writing docs section for every page you write or change in `docs/` and the README. Keep this section, and the `@CONTRIBUTING.md` import in it, when rewriting this file.

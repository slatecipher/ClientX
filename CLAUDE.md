# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

ClientX turns typed method declarations into HTTP API clients, the way FastAPI turns them into server endpoints. A subclass of `ClientX` declares each endpoint as a method with an empty body and a verb decorator (`@method.get("/users/{user_id}")`). ClientX reads the signature once, then builds and sends an `httpx2` request on each call. Python 3.12+, on [httpx2](https://github.com/pydantic/httpx2) and [Pydantic v2](https://github.com/pydantic/pydantic). Pre-1.0.

## Commands

```bash
uv sync --all-groups --reinstall-package clientx   # install; rerun after changing pyproject.toml (the version comes from metadata)
make check            # lint + typecheck + test
make lint             # ruff format + ruff check --fix on src, test, docs_src and scripts, then make docs
make typecheck        # pyright on src, docs_src and scripts (strict) and test/test_typing.py, then mypy on test/test_typing.py; gates CI
make typecheck-tests  # pyright on test/; advisory in CI
make docs             # copy the samples in docs_src/ into the pages, and fill docs/reference.md from the docstrings
make test-ci          # pytest with the 95% coverage gate CI uses (make test: without the gate)
make release-pr       # maintainer: open the release PR and its draft release (CONTRIBUTING.md's Releasing)
uv run pytest test/test_paths.py                       # one file
uv run pytest test/test_paths.py::test_name --no-cov   # one test, without coverage
```

- Ruff wraps code at 120 columns, and docstrings and comments at 80 (W505). `make lint` doesn't fix W505: rewrap by hand.
- Pyright is strict on `src`: complete annotations, and explicit types on empty containers and dataclass default factories.
- CI runs the tests on Python 3.12 to 3.15, and on the lowest dependency versions `pyproject.toml` allows.

## Architecture

An endpoint goes through three stages. Every check that can run before a call runs in the first two, so a mistake raises `DefinitionError` when its module is imported. Don't add call-time work that could be done there.

- **Decoration** (`_method.py`): each verb in `clientx.method` is a `Method`, but `websocket`, a `WebSocketMethod`, whose wrappers open httpx2's session (`websocket()`) instead of sending a request, and which takes only the options a handshake has. Importing httpx2's session types needs wsproto (`clientx[ws]`), so `_method.py` imports them only under `TYPE_CHECKING`, and `_endpoint.py` only when a WebSocket endpoint is defined. A verb's decorator calls `inspect_signature` (`_signature.py`) and builds an `Endpoint` (`_endpoint.py`), whose `__post_init__` checks the parameters, return annotation, `stream=`, `decoder=` and `headers=`, and picks the decoder (`_decoding.py`). It returns a sync or an async wrapper, by the method's kind, and registers wrapper → endpoint in `_registry.py`.
- **Class creation** (`_client.py`, `_class_setup.py`): `__init_subclass__` on `ClientX`, `AsyncClientX`, `Resource` and `AsyncResource` checks the class body, stores a client's class arguments (`base_url`, checked to be absolute, `user_agent` and `headers`), claims its endpoints (an endpoint has one owner class), joins a resource's prefix, tags and headers onto them, reads the resources a resource declares (annotations such as `dns: Dns`, bound to the client's by `_DeclaredResource` in `_client.py`, and checked when the client class is created, nested mounts included), then calls `Endpoint.set_up_request_plan()` now that the path is final: it builds the endpoint's request model (`build_request_model` in `_request_model.py`), checks it (`check_request_model` in `_request_rules.py`), and works out each argument's route (`plan_routes` in `_request_routes.py`).
- **Call** (the wrappers in `_method.py`): deprecation warning → `client_of` (walks resource parents up to the client) → `Endpoint.bind` (the arguments, and which ones the caller passed) → `Endpoint.request_arguments`: `validate_call` validates the passed arguments with the request model, raising `ArgumentError`, then `build_request` in `_builder.py` builds the URL path and `build_request` arguments from the validated model by the routes → `build_request` and `send` on the client itself → `httpx2.HTTPStatusError` for a 4xx or 5xx unless `raise_for_status` is off → the open response for `stream=True`, or else `decode` / `adecode`.

Where the rules are written down:

- `_request_model.py`'s module docstring: the request model, one pydantic model per endpoint built with `create_model`, with a field per parameter (its full annotation and default), the settings ClientX gives it (lax, by name, extra arguments forbidden), the checks that run on the parameters before it's built (nested helpers, defaults and factories, names a model can't hold), and how `validate_call` validates each call. `describe_errors` writes pydantic's errors for messages here and in tools.
- `_request_rules.py`'s module docstring: the rules checked on the model's fields when the class is defined: placeholders, which parameters need helpers, what each argument takes (judged by the serialization schema, so by what a value dumps to), files and raw bodies (`SkipValidation` on those holding a binary file, a stream or `Any`), one kind of body, key clashes. Each rule is one `if` in `check_request_model`.
- `_request_schema.py`'s module docstring: what the rules and the routes both read: each field's serialization schema (`request_schema`, with a type pydantic can't describe marked rather than failing), whether it dumps to a plain value, and which parameters are spread and the keys each value is sent under.
- `_request_routes.py`'s module docstring: where each field goes (`FieldRoute`): the path, its helper's `build_request` argument and key, spreading, and when the lone `Json()` parameter is the whole body. `Send` keeps only `embed` (`Json()`) and `json_part` (`Form()`); pydantic's `exclude_if` leaves a value out.
- `_builder.py`'s module docstring: how one call's validated model becomes the request by the routes: path encoding, text, `None` left out (or `null` in JSON for a `None` passed explicitly), files, the body, and NaN. The builder never reads annotations or `Send`.
- `_tools.py`'s module docstring: how endpoints become tools for a model (`clientx.tools`): names, which endpoints are left out, descriptions, compact schemas, calls and `ToolError`'s messages. Tools are built from each `Endpoint` the registry knows; an endpoint tool validates with the request model, a `@tool` method with its own model from the same `arguments_model`. `ToolSet` and `AsyncToolSet` hold `@tool` methods off a client (`set_up_tool_set` in `_class_setup.py` checks them). Nothing there depends on an AI library.
- `_decoding.py`'s module docstring: how the return annotation decides decoding (`-> None`, `Response`, `str`, `bytes`, `Iterator[str]` or `Iterator[bytes]`, anything else through a `TypeAdapter`).
- `_headers.py`: fixed headers, the `headers=` of a client class, a resource or a decorator: one check for all three (no `User-Agent`, credentials or `Cookie`, ASCII only) and the merge, name by name. A client's go on the client; a resource's and an endpoint's are merged under the `Header()` arguments in `Endpoint.request_arguments`.
- `_lazy.py`'s module docstring: lazy mounts (`clientx.lazy`): how a `lazy_resource` counts as a mount, is skipped by the checks at class creation, and runs them when it loads.
- `_paths.py` parses a path template; `_annotations.py` tells what a type is (plain value, file, model, helper metadata) for the rules and routes.
- `_signature.py`: one `ParameterInfo` per parameter, with `Annotated` kept and PEP 695 `type` aliases expanded. A parameter's helper is the last `clientx.arguments` mark in its outermost `Annotated`. The helpers wrap `pydantic.Field` and append their `HttpxArgument` to its metadata (`_arguments.py`).
- `_types.py`: shared types: `HttpxArgument`, `Send`, the type aliases, and TypedDicts that mirror httpx2's signatures (`HttpxClientOptions`, `AsyncHttpxClientOptions`, `BuildRequestKwargs`); a test in `test_clients.py` fails when httpx2's parameters change. It's the only module that imports httpx2's private modules or touches a client's private attributes (`client_transport` and `wrap_transports`, which `retry=` uses).

Rules that span modules:

- `ClientX` is an `httpx2.Client`, and `AsyncClientX` an `httpx2.AsyncClient`. An endpoint or mounted resource can't reuse a name the base class has, which includes all of httpx2's (`get`, `send`, `headers`...), so ClientX keeps its own state in `__clientx_*__` dunders. Those names are free on a resource.
- `def` endpoints go on `ClientX` and `Resource`, `async def` endpoints on `AsyncClientX` and `AsyncResource`, and a resource mounts only on its own kind. A mounted resource is a descriptor that returns a copy bound to its parent. Prefixes are absolute: they don't add up through nesting.
- The decorator protocols in `_method.py` limit each overload to one kind of class, so only one can match even with `Any` (if two matched, mypy would treat the endpoint as untyped), and repeat the `def` overload last, so both checkers' errors name it. Type checkers can't reject an `async def` endpoint on a sync class; the check at class creation does.
- ClientX percent-encodes path values, `.` and `..` segments included. Never pre-encode them in tests or docs.

## Tests

- Tests go through the public API, one file per feature (`test_paths.py`, `test_query_and_headers.py`, `test_bodies.py`, `test_spreading.py`, `test_responses.py`, `test_clients.py`, `test_endpoints.py`, `test_validation.py`, `test_tools.py`); internals are tested directly only where that's simpler (`test_signature.py`).
- pytest runs in strict mode and `importlib` import mode, so test modules can't import each other: shared helpers are fixtures in `conftest.py`. Send requests through `mock_transport(sent=None, handler=None, *, status=200, **response)`, which records each request in `sent` and serves async clients too. Async tests use anyio (`@pytest.mark.anyio`). A streamed response body must be an iterator: a `bytes` body is read at once.
- `test/test_typing.py` is the static typing contract, checked by pyright and mypy in `make typecheck`, on its own, so it keeps its own transport instead of the fixtures. It uses `assert_type`, and each line that must be rejected has one comment per checker: `# type: ignore[code]  # pyright: ignore[rule]`. Pyright ignores `# type: ignore` (`enableTypeIgnoreComments = false`), so elsewhere in `test/` suppress it with `# pyright: ignore[rule]`.

## Docs

- `README.md` is the PyPI page: short, with absolute GitHub links into the guide in `docs/`, whose pages link to each other relatively. `llms.txt` is the index for AI assistants: the rules, each linking to the section that explains it, a tested example, and a link to every page. Detail goes in `docs/`, not there. Keep the rules' numbers: the clientx-sdk skill cites them. `make docs` (`scripts/llms_full.py`) joins `llms.txt` and the pages it lists into `llms-full.txt`; never edit that file.
- Code samples are modules in `docs_src/<page>/<name>.py`, checked by `make lint` and `make typecheck` and run by `test/test_docs.py` up to their first request. A page shows a copy after a `<!-- docs_src/... -->` comment: edit the file, then run `make docs` (`scripts/sync_docs.py`), which `make lint` runs too. The tests fail while a copy is stale or a ```` ```python ```` block has no file; a deliberate fragment is fenced ```` ```python no-check ````.
- `docs/reference.md` is written by hand, except each block between `<!-- api: clientx.Name -->` and `<!-- /api -->`, which `make docs` (`scripts/api_reference.py`, on griffe) writes from the name's signature and docstring; `test/test_docs.py` fails while one is stale. Change the docstring, not the block. A class shows its `__init__` (none without its own), its `__init_subclass__` the class statement (`class Subclass(ClientX, base_url=...)`), an instance such as `method.get` its class's `__call__`, overloads their parameters merged, a private `type` alias or constant its value, a private class, such as `HttpxClientOptions`, or a private parameter, such as `Tool`'s `_call`, nothing, an import renamed with `as` its real path, and a `TypedDict` its class body and a table of its keys' docstrings. A block that names several objects, as the request helpers' does, shows a table of their docstrings; each helper's follows its assignment in `arguments.py`. Signatures there are fenced ```` ```py ````, which the samples test doesn't claim.
- Snippets use `from clientx import method` and `@method.get(...)`, put `clientx` imports in the third-party block next to `httpx2` and `pydantic`, and send credentials only through httpx2's `auth=`. Link to httpx2's docs rather than restating them.

## Conventions and releasing

@CONTRIBUTING.md is the source of truth for commit messages, branch names, pull request descriptions, labels, docstrings, and the release steps. Follow it for every commit and pull request, its Docstrings section for every docstring you write or change, and its Writing docs section for every page you write or change in `docs/` and the README. Keep this section, and the `@CONTRIBUTING.md` import in it, when rewriting this file.

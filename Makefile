CODE := src test docs_src scripts

.PHONY: lint lint-ci typecheck typecheck-tests test test-ci docs check release-pr

# Formats and fixes, then updates the docs from the formatted code.
lint:
	uv run ruff format $(CODE)
	uv run ruff check --fix $(CODE)
	$(MAKE) docs

lint-ci:
	uv run ruff format --check $(CODE)
	uv run ruff check $(CODE)

# Gates CI. Paths on the command line override `include` in pyproject.toml,
# so this stays scoped to the shipped package, the docs' samples and scripts,
# even though `include` is wider. test/test_typing.py is the static typing
# contract for decorated endpoints, so it gates alongside src rather than riding
# the advisory test check.
typecheck:
	uv run pyright src docs_src scripts test/test_typing.py
	uv run mypy

# Advisory: reported in CI via continue-on-error, never blocks a merge.
typecheck-tests:
	uv run pyright test

test:
	uv run pytest

# CI fails below 95% line coverage, so new code arrives with its tests. Only here: local runs of
# a single test file would always fall short.
test-ci:
	uv run pytest --cov=clientx --cov-report=term-missing --cov-fail-under=95

# Copies each sample in docs_src/ into the code block that shows it in the docs,
# fills docs/reference.md's generated blocks from the docstrings, then joins
# llms.txt and the pages it lists into llms-full.txt.
docs:
	uv run python scripts/sync_docs.py
	uv run python scripts/api_reference.py
	uv run python scripts/llms_full.py

check: lint typecheck test

# Opens the release pull request and its draft release, with the version the
# changelog calls for, or VERSION=X.Y.Z. See "Releasing" in CONTRIBUTING.md.
release-pr:
	uv run python scripts/release.py pr $(if $(VERSION),--version $(VERSION))
# Changelog

All notable changes to `clientx-generate` are documented here. ClientX's own changes are in [its changelog](../../CHANGELOG.md).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). It's experimental: before 1.0, the code it writes may change between minor versions.

## [Unreleased]

### Added

- `clientx generate` (also installed as `clientx-generate`) writes a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON, as a package with a resource module per tag, loaded lazily. Models come from the spec's schemas, a resource from each tag (or each first path segment, for a spec without tags), and docstrings from its summaries and descriptions. The client is bare, the base URL and its resources: it writes what the spec states, and auth, error models, paging and tool hints are left to your own code. An async client is written beside the sync one; `--no-sync` or `--no-async` leaves either out.
- A discriminated schema becomes a union that also decodes a variant it doesn't know, and an enum is open to new values where a response is decoded. Its options can live in `clientx-generate.toml`, or in `[tool.clientx-generate]` in `pyproject.toml`, so `clientx generate` alone regenerates the client, its `[methods]` table keeps method names you choose, and `words` keeps a spec's own mixed-case words, such as a brand, whole in names.
- An operation ClientX can't express, such as one with a cookie parameter, is skipped with a warning, or fails the command with `--strict`; an optional parameter it can't express is left out, with a warning. What the spec states goes in the package's `_generated/` folder, replaced on every run; `client.py`, which subclasses the generated clients, `models.py` and `__init__.py` are written once and are yours to change. It writes only to a new or empty directory, or to one with a `_generated/` it wrote.
- It's a tool for development: the code it writes needs only `clientx`. See [Generating a client from an OpenAPI spec](https://github.com/slatecipher/ClientX/blob/mainline/docs/generate.md).

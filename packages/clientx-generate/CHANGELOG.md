# Changelog

All notable changes to `clientx-generate` are documented here. ClientX's own changes are in [its changelog](../../CHANGELOG.md).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). It's experimental: before 1.0, the code it writes may change between minor versions.

## [Unreleased]

### Added

- `clientx generate` (also installed as `clientx-generate`) writes a ClientX client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON: one module for a small spec, or a package with a resource module per tag, loaded lazily, for a large one. Models come from the spec's schemas, a resource from each tag (or each first path segment, for a spec without tags), an `httpx2.Auth` class from each API key or bearer scheme, and docstrings from its summaries and descriptions. An async client is written beside the sync one, unless `--sync-only`.
- A discriminated schema becomes a union that also decodes a variant it doesn't know, and an enum is open to new values where a response is decoded. An operation that pages by offset gets an `iter_` twin, error responses give the client its `error_model=`, or `--error-model` names one, and `--names` keeps method names you choose.
- An operation ClientX can't express, such as one with a cookie parameter, is skipped with a warning, or fails the command with `--strict`; an optional parameter it can't express is left out, with a warning. An output that exists is replaced only with `--overwrite`.
- It's a tool for development: the code it writes needs only `clientx`. See [Generating a client from an OpenAPI spec](https://github.com/slatecipher/ClientX/blob/mainline/docs/generate.md).

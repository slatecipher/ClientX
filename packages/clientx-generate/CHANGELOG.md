# Changelog

All notable changes to `clientx-generate` are documented here. ClientX's own changes are in [its changelog](../../CHANGELOG.md).

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html). It's experimental: before 1.0, the code it writes may change between minor versions.

## [Unreleased]

### Added

- `clientx generate` (also installed as `clientx-generate`) writes the models of an OpenAPI 3.0 or 3.1 spec, YAML or JSON, as one module, with a client class for its first server: Pydantic models from its object schemas and `type` aliases from the rest. An output that exists is replaced only with `--overwrite`.
- It's a tool for development: the code it writes needs only `clientx`.

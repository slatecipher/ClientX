# clientx-generate

Generate a [ClientX](https://github.com/slatecipher/ClientX) client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON. The output is the same ClientX code you'd write by hand: typed models, a resource per tag, and sync and async clients. It writes what the spec states in the package's `_generated/` folder, which every run replaces, and leaves auth, error models, paging and the like to `client.py`, a subclass written once and yours to change.

```bash
pip install clientx-generate
clientx generate openapi.yaml -o shop   # writes the shop package
```

Experimental: the code it writes may change between minor versions. See [Generating a client from an OpenAPI spec](https://github.com/slatecipher/ClientX/blob/mainline/packages/clientx-generate/docs/guide.md) for the options and how a spec maps to code.

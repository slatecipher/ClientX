# clientx-generate

Generate a [ClientX](https://github.com/slatecipher/ClientX) client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON. The output is the same ClientX code you'd write by hand: typed models, a resource per tag, auth classes, and sync and async clients.

```bash
pip install clientx-generate
clientx generate openapi.yaml -o shop.py   # one module, for a small spec
clientx generate openapi.yaml -o shop      # a package, for a large one
```

Experimental: the code it writes may change between minor versions. See [Generating a client from an OpenAPI spec](https://github.com/slatecipher/ClientX/blob/mainline/docs/generate.md) for the options and how a spec maps to code.

# clientx-generate

Generate a [ClientX](https://github.com/slatecipher/ClientX) client from an OpenAPI 3.0 or 3.1 spec, YAML or JSON. The output is the same ClientX code you'd write by hand. For now it writes the spec's models and the client class, without endpoints.

```bash
clientx generate openapi.yaml -o shop.py
```

Experimental: the code it writes may change between minor versions.

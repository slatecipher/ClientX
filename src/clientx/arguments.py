"""Request-part helpers built on `pydantic.Field`, exported by `clientx`.

A helper says which part of the request a parameter goes to. It takes
`pydantic.Field`'s arguments, and goes inside `Annotated`, with the default's
value after `=`:

```py
class UsersAPI(ClientX):
    @method.post("/users")
    def create(
        self,
        username: Annotated[str, Json(min_length=3)],
        dry_run: Annotated[bool, Query()] = False,
    ) -> None: ...
```

These raise `DefinitionError`:

- A parameter without a helper, unless it's named like a path placeholder.
- A helper as the default, or a default inside the helper.
- A helper on a model's field: the parameter's helper decides where they all go.

Each helper sets one argument of `httpx2.Client.build_request`:

    `Url`     `url`
    `Query`   `params`
    `Header`  `headers`
    `Body`    `content`, the raw body
    `Form`    `data`
    `File`    `files`
    `Json`    `json`

There's no `Cookie` helper: httpx2 is deprecating per-request cookies, so set
cookies on the client instead.

`Send`, next to the helper, changes how a parameter is sent. `DumpOptions`, a
verb's `dump_options=`, sets how an endpoint's values are dumped.
"""

from pydantic import Field

from clientx._arguments import bind_argument
from clientx._types import DumpOptions, HttpxArgument, Send

Url = bind_argument("Url", HttpxArgument.URL, Field)
"""Mark a path parameter, for example to describe it.

It's optional: a parameter fills the placeholder of its name without it. It
takes a plain value.
"""

Query = bind_argument("Query", HttpxArgument.PARAMS, Field)
"""Send the value as a query parameter.

It takes a plain value, a list of them, or a model, dataclass or mapping,
whose fields it spreads.
"""

Header = bind_argument("Header", HttpxArgument.HEADERS, Field)
"""Send the value as a header.

It takes a plain value, or a model, dataclass or mapping, whose fields it
spreads.
"""

Body = bind_argument("Body", HttpxArgument.CONTENT, Field)
"""Send the value as the raw body.

It takes `str`, `bytes`, or a stream of `bytes`.
"""

Form = bind_argument("Form", HttpxArgument.DATA, Field)
"""Send the value as a form field.

It takes a plain value, a list of them, or a model, dataclass or mapping,
whose fields it spreads.
"""

File = bind_argument("File", HttpxArgument.FILES, Field)
"""Send the value as a file in a multipart form.

It takes `bytes`, a binary file, a `(filename, content)` tuple, or a list of
them. The tuple can add a content type, then headers.
"""

Json = bind_argument("Json", HttpxArgument.JSON, Field)
"""Send the value as the JSON body, or as one of its fields.

A lone `Json()` parameter is the whole body. With several, each is a field.
It takes anything Pydantic can serialize.
"""

__all__ = ["Body", "DumpOptions", "File", "Form", "Header", "Json", "Query", "Send", "Url"]

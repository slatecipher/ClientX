"""Request-part helpers built on `pydantic.Field`, exported by `clientx`.

Each helper takes exactly the arguments of `pydantic.Field` and returns its
`FieldInfo`, marked with the part of the request it goes to. On an endpoint
parameter, put the helper inside `Annotated`. ClientX reads it only there, by
design: a helper as a parameter's default value raises `DefinitionError`, and so
does a default inside the helper. Put the default's value after `=`::

    class UsersAPI(ClientX):
        @method.post("/users")
        def create(
            self,
            username: Annotated[str, Json(min_length=3)],
            dry_run: Annotated[bool, Query()] = False,
        ) -> None: ...

Every parameter needs a helper, except one named like a path placeholder,
which fills it. ClientX doesn't guess where a parameter goes: a parameter
without a helper raises `DefinitionError`.

A `Query()`, `Header()` or `Form()` helper on a model, dataclass or
mapping parameter sends each of its fields to that part: with
`filters: Annotated[Filters, Query()]`, each field of `Filters` is a query
parameter. A helper on a model's own field raises `DefinitionError`, because
the parameter decides where all of its fields go.

The helpers align one-to-one with the arguments of
`httpx2.Client.build_request` that carry request data (every argument except
`method`, `timeout`, `extensions` and `cookies`), so `Body` is httpx's
raw `content` and `Json` its `json`. There's no `Cookie` helper: httpx2
is deprecating per-request cookies, so set cookies on the client instead. Each
helper, and the argument it marks:

    `Url`     `url`
    `Query`   `params`
    `Header`  `headers`
    `Body`    `content`, the raw body
    `Form`    `data`
    `File`    `files`
    `Json`    `json`

`Send` changes how a parameter is sent, put next to its helper in
`Annotated`: `ids: Annotated[list[str], Json(), Send(embed=True)]` sends a
lone list as `{"ids": [...]}` rather than as the whole body.

`DumpOptions`, a verb's `dump_options=`, sets how an endpoint's values are
dumped, such as `dump_options=DumpOptions(exclude_none=True)`.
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

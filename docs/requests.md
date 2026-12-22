# Building Requests

Each parameter after `self` sends one value. ClientX decides where it goes once, when the class is defined, and never guesses:

1. A parameter named like a `{placeholder}` in the path fills it.
2. Every other parameter has a helper, such as `Annotated[int, Query()]`, and goes where the helper says. A parameter without one raises `DefinitionError`, whose message suggests the helper it most likely needs.

<!-- docs_src/requests/overview.py -->
```python
from typing import Annotated

from clientx import ClientX, Header, Json, Query, Response, method
from pydantic import BaseModel


class NewPost(BaseModel):
    title: str
    body: str


class PostsAPI(ClientX):
    @method.get("/users/{user_id}/posts")
    def list_posts(
        self,
        user_id: int,
        page: Annotated[int, Query()] = 1,
        tag: Annotated[str | None, Query()] = None,
    ) -> Response: ...

    @method.post("/posts")
    def create_post(
        self,
        post: Annotated[NewPost, Json()],
        request_id: Annotated[str, Header()],
    ) -> Response: ...
```

Calling `list_posts` sends `page`'s default, and leaves `tag` out when it's `None`:

```python no-check
api.list_posts(7, tag="news")
```

```http
GET /users/7/posts?page=1&tag=news
```

Calling `create_post` sends the model as the JSON body, and `request_id` as a header:

```python no-check
api.create_post(NewPost(title="Hi", body="First post"), "r-1")
```

```http
POST /posts
request-id: r-1

{
  "title": "Hi",
  "body": "First post"
}
```

A parameter's name has no meaning of its own: one named `json` or `headers` follows the same rules as any other.

## The helpers

| Helper | Sends the value as | It takes |
|---|---|---|
| `Url()` | a path placeholder's value | a [plain value](#plain-values) |
| `Query()` | a query parameter | a plain value or a list of them, or a model, dataclass or mapping to [spread](#spreading-a-model-dataclass-or-mapping) |
| `Header()` | a header | a plain value, or a model, dataclass or mapping to spread |
| `Json()` | the JSON body, or one of its fields | anything Pydantic can turn into JSON |
| `Body()` | the raw body | `str`, `bytes`, or a stream of `bytes`: an iterable on a sync client, an async iterable on an async one |
| `Form()` | a form field | a plain value or a list of them, or a model, dataclass or mapping to spread; with [`Send(json_part=True)`](#send), any value, as a JSON part |
| `File()` | a file in a multipart form | `bytes`, a binary file, or a `(filename, content[, content_type[, headers]])` tuple, or a list of them; not `str` |

### Plain values

A path, query, header or form value must be a plain value: one Pydantic dumps to a single string, number or boolean.

- **A built-in type,** a `Literal` of them, or a `NewType` of one:
  - `str`, `int`, `float`, `bool`, `Enum`, `date`, `datetime`, `time`, `UUID`, `Decimal`, `bytes`.
- **A type of your own, with a serializer.** ClientX reads what a type dumps to from Pydantic's serialization schema. This one sends `str(point)`:

  ```python no-check
  point: Annotated[Point, PlainSerializer(str, return_type=str), Query()]
  ```

- **`Any`, or no annotation:** the escape hatch. The value is sent in Pydantic's JSON form, so a list or dict becomes one compact JSON text value. An object Pydantic doesn't know is sent as `str(value)`.
- **To repeat a key,** annotate the parameter as a list: `tags: Annotated[list[str], Query()]`.

Any other type raises `DefinitionError` when the class is defined. So does one whose dumped form Pydantic can't tell, such as a class of your own without a serializer.

> [!NOTE]
> A Pydantic secret raises `DefinitionError` in any part, JSON included. Pydantic dumps it as `**********`, so the API would get the stars. Pass credentials with the client's `auth=` instead (see [Authentication](configuration.md#authentication)).
> - Secrets: `SecretStr`, `SecretBytes`, `Secret[...]`.

### Helper arguments

The helpers are built on `pydantic.Field` and take its arguments. These matter most:

- **`alias=`** is the name the value is sent under: `Annotated[int, Query(alias="userId")]`.
- **A constraint,** such as `ge=1`, is checked on every call (see [Validating arguments](#validating-arguments)).
- **`description=`** describes the parameter, for example in a tool's schema.

### Defaults

- **A default goes after `=`,** as for any parameter: `page: Annotated[int, Query()] = 1`.
- **Not inside `Annotated`:** `Query(default=1)`, `Query(1)` or `Field(default=1)` there raises `DefinitionError`, since type checkers don't see it.
- **Not a helper or `Field` after `=`:** `page: int = Query(1)` raises `DefinitionError`. With `= Query()`, a required argument would look optional.
- **A `default_factory` goes inside the helper,** with `= None` after it, so type checkers see the argument as optional. This one sends `[]` when the caller leaves it out:

  ```python no-check
  tags: Annotated[list[str] | None, Json(default_factory=list)] = None
  ```

## Path parameters

Each `{placeholder}` in the path, a [resource's prefix](resources.md#prefixes) included, is filled from the parameter with the same name. That parameter must be a [plain value](#plain-values). For a value that spans segments, such as a file path, use `{name:path}`:

<!-- docs_src/requests/path_parameters.py -->
```python
from clientx import ClientX, Response, method


class ReposAPI(ClientX):
    @method.get("/repos/{owner}/{repo}/contents/{file_path:path}")
    def get_file(self, owner: str, repo: str, file_path: str) -> Response: ...
```

```python no-check
api.get_file("ada", "notes", "docs/intro.md")
```

```http
GET /repos/ada/notes/contents/docs/intro.md
```

A value becomes text, as a query value does (see [Values as text](#values-as-text)), and is then percent-encoded. So a value such as `"a/b"` or `"../admin"` stays one path segment, and can't add a query string. `{name:path}` keeps the slashes, and still encodes each segment.

Don't encode values yourself: a `%` would be encoded again.

### Mistakes caught when the class is defined

`Url()` is optional, and only marks a path parameter, for example to describe it. These raise `DefinitionError` when the class is defined:

- **A placeholder that names no parameter.**
- **A path parameter that can be `None`,** such as `str | None`, or that has a helper other than `Url()`.
- **A `Url()` parameter with no placeholder.**
- **A `Url()` with an `alias=`:** a path parameter is matched to its placeholder by name.
- **A brace that isn't part of a placeholder,** `{{` and `}}` included: there are no literal braces.
- **A placeholder that isn't a name,** such as `{user-id}`, or a converter other than `path`, such as `{user_id:int}`.

### Values that would change the path

These raise `ArgumentError` before anything is sent, with the parameter's name in its `parameter` attribute:

- **`None`,** which would be sent as `null`. It can only come through `Any`, or a parameter without an annotation.
- **An empty value:** `/users/{user_id}` with `""` would call `/users/`.
- **In a `{name:path}` value,** a leading, trailing or doubled slash.

## Query parameters and headers

`Query()` sends a value as a query parameter, and `Header()` as a header:

<!-- docs_src/requests/query_and_headers.py -->
```python
from enum import Enum
from typing import Annotated

from clientx import ClientX, Header, Query, Response, method


class Sort(Enum):
    NEWEST = "newest"
    OLDEST = "oldest"


class ItemsAPI(ClientX):
    @method.get("/items")
    def list_items(
        self,
        item_type: Annotated[str, Query(alias="type")],
        sort: Annotated[Sort, Query()] = Sort.NEWEST,
        tags: Annotated[list[str] | None, Query()] = None,
        request_id: Annotated[str | None, Header()] = None,
    ) -> Response: ...
```

```python no-check
api.list_items("book", Sort.OLDEST, tags=["new", "used"], request_id="r-1")
```

```http
GET /items?type=book&sort=oldest&tags=new&tags=used
request-id: r-1
```

### Rules for both

- **Names.** A value is sent under its helper's `alias`, or else under the parameter's name.
- **`None`.** A value of `None` is left out, and so are an empty list and a `None` in one. So an optional parameter defaults to `None`.
- **Defaults.** A default that isn't `None` is sent, like any other value. To let the server apply its own default, make yours `None`.
- **One key, one value.** Two values under one key raise `DefinitionError` when the class is defined, since one would be lost. Examples are two parameters with the same alias, or a parameter and a field of a spread model.
- **Keys known only at the call.** A spread mapping's key that clashes raises `ArgumentError` before anything is sent, whatever the parameters' order. So does a key that's one of the endpoint's [fixed headers](resources.md#headers): a key the caller chooses can't replace a value you set.
- **The client's own.** Values set with the client's `params=` and `headers=` are sent too. An endpoint's value under the same name replaces the client's.

### Values as text

Each value is sent as text:

| Value | Sent as |
|---|---|
| `str` | As is |
| `Enum` | Its value |
| `date`, `time`, `datetime` | ISO 8601 text |
| `UUID`, `Decimal` | Its string |
| `bytes` | UTF-8 text |
| A number or `bool` | JSON text: `2`, `1.5`, `true` |
| A list or dict, through `Any` | Compact JSON text, as in a JSON body |
| Any other object, through `Any` | `str(value)` |

- A `Literal` or `NewType` of these types is sent as the value it holds.
- A type with a serializer is sent as what it dumps to.
- Any other type can only come through `Any`.
- A value that can't become text, such as `bytes` that aren't UTF-8, raises `ArgumentError` before anything is sent.

### Query parameters

- **A list repeats the key:** `tags=new&tags=used`, and so does a list of form fields. A tuple or set repeats it too, but a set's order can change from run to run, and the URL with it. Use a list for a fixed order. For one comma-joined value, `tags=new,used`, see [Comma-separated lists](#comma-separated-lists).
- **A `str` or a list.** A parameter typed `str | list[str]` takes either, decided by the value at the call. A `str` passed for a `Sequence[str]` is one value, not one per character.

### Headers

- **Names.** Underscores become hyphens, so `request_id` is sent as `request-id`. An alias is used exactly as given.
- **Case.** Header names are compared ignoring case, so `Request-ID` and `request-id` are one key, and clash.
- **One value each.** A header takes a plain value, not a list. Join several with a serializer, as in [Comma-separated lists](#comma-separated-lists).
- **Fixed headers.** A header that's the same on every call goes in the decorator's or the resource's `headers=` instead (see [Headers](resources.md#headers)). A `Header()` parameter with the same name overrides it when the call passes a value. A spread mapping's key with that name raises `ArgumentError`.
- **Names a spread mapping can't set.** A name you declare, as a parameter, alias or model field, isn't limited. A spread mapping's keys come from the caller, so these raise `ArgumentError` before anything is sent:
  - The headers `headers=` can't set: `User-Agent`, `Authorization`, `Proxy-Authorization`, `Cookie`.
  - The headers httpx2 sets from the request: `Host`, `Content-Length`, `Transfer-Encoding`.
- **ASCII only.** A header name that isn't ASCII raises `DefinitionError` when the class is defined, or `ArgumentError` for a spread mapping's key. A value that isn't ASCII raises `ArgumentError` before anything is sent: encode other text as the API expects.

### Comma-separated lists

Some APIs take a list as one value, as in `area=KS,MO`, and read a repeated key as its last value. `area=KS&area=MO` would then silently ask only for `MO`. OpenAPI calls this style `explode: false`.

ClientX has no setting for it. A type with Pydantic's `PlainSerializer` joins the list into one string, in a query parameter, a header or a form field alike:

<!-- docs_src/requests/comma_separated.py -->
```python
from typing import Annotated

from clientx import ClientX, Header, Query, method
from pydantic import BaseModel, PlainSerializer

type CommaSeparated = Annotated[list[str], PlainSerializer(",".join, return_type=str)]


class Alert(BaseModel):
    id: str
    headline: str


class WeatherAPI(ClientX, base_url="https://api.weather.example"):
    @method.get("/alerts")
    def alerts(
        self,
        area: Annotated[CommaSeparated | None, Query()] = None,
        fields: Annotated[CommaSeparated | None, Header(alias="X-Fields")] = None,
    ) -> list[Alert]: ...
```

```python no-check
api.alerts(area=["KS", "MO"], fields=["id", "headline"])
```

```http
GET /alerts?area=KS%2CMO
X-Fields: id,headline
```

- **The caller passes a list,** validated as `list[str]`, and a [tool](tools.md)'s schema shows a list too. Only the value sent is joined.
- **The comma in a query value is percent-encoded,** as `%2C`, as httpx2 encodes every query value. Most servers decode it before splitting on commas, as api.weather.gov does.
- **An empty list is sent as an empty value,** `area=`, since it dumps to `""`. Make the parameter optional, as above, and pass `None` to leave it out.
- **Other items or separators:** join them in the serializer. This one joins a `list[int]` with `|`:

  ```python no-check
  PlainSerializer(lambda v: "|".join(map(str, v)), return_type=str)
  ```

## Bodies

A request has one kind of body: JSON, raw content, or a form. Parameters that would make two kinds, such as a `Json()` and a `Form()` parameter, raise `DefinitionError` when the class is defined. Query parameters and headers go with any body.

### JSON

A parameter marked `Json()` goes to the JSON body. Several are sent as the fields of one JSON object:

<!-- docs_src/requests/json_fields.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Response, method


class UsersAPI(ClientX):
    @method.patch("/users/{user_id}")
    def update(
        self,
        user_id: int,
        name: Annotated[str | None, Json()] = None,
        nickname: Annotated[str | None, Json()] = None,
    ) -> Response: ...
```

- `update(1, name="Ada")` sends `{"name":"Ada"}`. `nickname` is left at its `None` default, so it's left out.
- `update(1, nickname=None)` sends `{"nickname":null}`, as a PATCH that clears a field needs.
- `update(1)` sends no body.

**The whole body or a field:**

- **One parameter that isn't a plain value, or is typed `Any`, is the whole body.** `post: Annotated[NewPost, Json()]` sends the model's JSON, and `items: Annotated[list[Item], Json()]` sends the list.
  - To send it under its name instead, add [`Send(embed=True)`](#send). This one sends `{"ids": [...]}`:

    ```python no-check
    ids: Annotated[list[str], Json(), Send(embed=True)]
    ```

  - A second `Json()` parameter moves the first under its name, as in FastAPI. `Send(embed=True)` keeps the body's shape fixed if you might add one later.
- **Otherwise, each JSON parameter is a field** of a JSON object, under its alias or name.

**How values are sent,** as Pydantic sends them in JSON mode:

- **A model** uses its own serializers and is sent by alias: `user_id: int = Field(alias="userId")` is sent as `"userId"`.
- **Dates, UUIDs and enums** become JSON values.
- **A model's field that's `None`** is sent as `null`. To leave it out, give the field `Field(exclude_if=lambda v: v is None)`.
- **A JSON field left at its `None` default** is left out, and one passed explicitly as `None` is sent as `null`.
- **A default other than `None`** is sent, as in the query string.
- **A body parameter that's `None`** sends no body.
- **A value Pydantic can't serialize,** or one holding NaN or infinity, which JSON can't hold, raises `ArgumentError` before anything is sent.

### Raw content

`Body()` sends the body as it is. It takes:

- **A `str` or `bytes`.**
- **A stream of `bytes`:** an iterable on a sync client, and an async iterable on an async one. Pydantic can't validate a stream, so it needs Pydantic's `SkipValidation`, which passes it on as it is (see [Validating arguments](#validating-arguments)):

  ```python no-check
  chunks: Annotated[Iterator[bytes], Body(), SkipValidation]
  ```

Anything else, or a stream of the other kind, raises `DefinitionError` when the class is defined. An endpoint takes at most one `Body()` parameter.

Set the content type with a header:

<!-- docs_src/requests/raw_content.py -->
```python
from typing import Annotated

from clientx import Body, ClientX, Header, Response, method


class NotesAPI(ClientX):
    @method.put("/notes/{note_id}")
    def save(
        self,
        note_id: int,
        text: Annotated[str, Body()],
        content_type: Annotated[str, Header(alias="Content-Type")] = "text/markdown",
    ) -> Response: ...
```

### Forms and files

`Form()` parameters are sent as form fields, URL-encoded. With a `File()` parameter, they're sent together as a multipart form:

<!-- docs_src/requests/files.py -->
```python
from typing import Annotated

from clientx import ClientX, File, Form, Response, method


class ProfilesAPI(ClientX):
    @method.post("/profile/avatar")
    def upload_avatar(
        self,
        image: Annotated[tuple[str, bytes, str], File()],
        caption: Annotated[str, Form()] = "",
    ) -> Response: ...
```

This call sends a multipart form with the file `image` and the field `caption`:

```python no-check
api.upload_avatar(("me.png", data, "image/png"))
```

A file is one of:

- **`bytes`.**
- **A binary file:** `open(path, "rb")`, `io.BytesIO`, `IO[bytes]`.
- **A `(filename, content[, content_type[, headers]])` tuple,** where `headers` is a mapping of the file part's own headers.

A few rules:

- **A list of files** sends each under the same field, and leaves out a `None` in it. A tuple is one file, so a list of files is a `list`, not a tuple. Several `File()` parameters can share a field with an alias, too.
- **A `str` isn't a file:** httpx2 would send the text itself as the file's content. Open the file yourself, or pass text as `bytes`. Any other type raises `DefinitionError` when the class is defined.
- **A binary file needs Pydantic's `SkipValidation`,** and so does a tuple holding one. Pydantic can't validate a binary file, so it's passed on as it is. `bytes`, and tuples and lists of `str` and `bytes`, are validated and need none:

  ```python no-check
  report: Annotated[BinaryIO, File(), SkipValidation]
  ```

- **The encoding can change from call to call.** Without a file or a JSON part, the form is sent URL-encoded. So with an optional `File()` parameter, or an optional JSON part, the encoding depends on whether one is sent.

Some APIs take a JSON document as one part of a multipart form, next to the files. Add [`Send(json_part=True)`](#send) to a `Form()` parameter:

<!-- docs_src/requests/json_part.py -->
```python
from typing import Annotated

from clientx import ClientX, File, Form, Response, Send, method
from pydantic import BaseModel


class Message(BaseModel):
    content: str


class MessagesAPI(ClientX):
    @method.post("/channels/{channel_id}/messages")
    def send_message(
        self,
        channel_id: int,
        message: Annotated[Message, Form(alias="payload_json"), Send(json_part=True)],
        attachments: Annotated[list[tuple[str, bytes]] | None, File()] = None,
    ) -> Response: ...
```

This call sends a multipart form with a `payload_json` part holding `{"content":"Hi"}`, and the file under `attachments`:

```python no-check
api.send_message(7, Message(content="Hi"), [("a.png", data)])
```

- **Its value can be anything** Pydantic can serialize.
- **It's sent as a part of its own,** as JSON with the `application/json` content type.
- **It makes the form multipart,** even without a file.
- **A `None` value** sends no part.

## Spreading a model, dataclass or mapping

A model, dataclass or mapping marked `Query()`, `Header()` or `Form()` is spread into that part. Each field is sent as a separate value, under its alias or name, and each item of a mapping under its own key:

<!-- docs_src/requests/spreading.py -->
```python
from typing import Annotated

from clientx import ClientX, Query, Response, method
from pydantic import BaseModel


class Filters(BaseModel):
    state: str = "open"
    assignee: str | None = None
    labels: list[str] = []


class IssuesAPI(ClientX):
    @method.get("/issues")
    def search(self, filters: Annotated[Filters, Query()]) -> Response: ...
```

```python no-check
api.search(Filters(labels=["bug", "ui"]))
```

```http
GET /issues?state=open&labels=bug&labels=ui
```

- **Each field follows the part's rules,** as a parameter would, so a header's underscores become hyphens. It must be a plain value or, except in a header, a list of them. A field that doesn't fit raises `DefinitionError` when the class is defined.
- **A field that's `None` is left out.** Every other field is sent, defaults included. To leave a field out, give it `Field(exclude_if=...)` in the model.
- **A model's own serializers apply,** and its fields are sent by alias. A computed field is sent like a field.
- **A model with a `model_serializer`,** or a parameter with its own `PlainSerializer` or `WrapSerializer`, is spread by what it dumps, each key as it is, like a mapping. Its keys are known only at the call, so a clash with them isn't caught when the class is defined.
- **A serializer to a plain value** sends the model as that one value, not spread. A serializer to a list repeats the key. Give it a `return_type`, or a return annotation, so ClientX can tell.
- **A list in a header,** from a field or mapping typed `Any`, is sent as one value, as JSON text.

These raise `DefinitionError` when the class is defined:

- **A model with `extra="allow"`:** only its declared fields would be sent, and its extra fields dropped without a word. Declare the fields it sends, or send it as JSON with `Json()`, which keeps the extras.
- **A helper on a model's field,** such as `assignee: Annotated[str, Header()]`: the parameter's helper decides where all of the model's fields go.

## Send

The helper says where a parameter goes, and `Send` says how it's sent there. Put it in the parameter's outermost `Annotated`, next to the helper. Its options:

| Option | Works with | Effect |
|---|---|---|
| `embed=True` | `Json()` | Sends a lone JSON parameter under its alias or name, as a field of a JSON object, instead of as the whole body. FastAPI's `Body(embed=True)` does the same for the request it receives. |
| `json_part=True` | `Form()` | Sends the parameter's value as its own part of a multipart form, as JSON with the `application/json` content type, as some APIs take next to files (see [Forms and files](#forms-and-files)). |

### A lone JSON value under its name

Many APIs take a body such as `{"ids": [...]}`. Without `embed`, a lone `ids: Annotated[list[str], Json()]` would be the whole body, `[...]`:

<!-- docs_src/requests/send_embed.py -->
```python
from typing import Annotated

from clientx import ClientX, Json, Query, Response, Send, method


class HostsAPI(ClientX):
    @method.post("/devices/actions")
    def contain(
        self,
        action_name: Annotated[str, Query()],
        ids: Annotated[list[str], Json(), Send(embed=True)],
    ) -> Response: ...
```

```python no-check
api.contain("contain", ["host-1", "host-2"])
```

```http
POST /devices/actions?action_name=contain

{
  "ids": [
    "host-1",
    "host-2"
  ]
}
```

To send it under another name, set `alias=` on its helper. This one sends `{"deviceIds": [...]}`:

```python no-check
ids: Annotated[list[str], Json(alias="deviceIds"), Send(embed=True)]
```

### Rules for `Send`

- **With several `Send`** in one `Annotated`, such as one from a `type` alias and one on the parameter, the last one wins whole, as the last helper does.
- **An option on a part that doesn't take it,** such as `embed` outside `Json()`, does nothing.
- **A `Send` in the wrong place** raises `DefinitionError` when the class is defined:
  - On a path parameter, nested inside the parameter's type, or on a model's field.

## Dump options

ClientX dumps each value with Pydantic's `model_dump` in JSON mode. A verb's `dump_options=` takes a `DumpOptions`, whose options are passed on to it for every value of the endpoint:

| Option | Effect |
|---|---|
| `exclude_unset=True` | Leaves out fields that weren't set, so a PATCH sends only what changes. |
| `exclude_none=True` | Leaves out fields that are `None`, rather than sending `null`. |
| `exclude_defaults=True` | Leaves out fields equal to their default. |
| `context=...` | Passed to your serializers, as `info.context`. |

<!-- docs_src/requests/dump_options.py -->
```python
import datetime
from typing import Annotated

from clientx import ClientX, DumpOptions, Json, Response, method
from pydantic import BaseModel, SerializationInfo, field_serializer


class ProfileUpdate(BaseModel):
    display_name: str | None = None
    bio: str | None = None


class Event(BaseModel):
    name: str
    day: datetime.date

    @field_serializer("day")
    def _day(self, day: datetime.date, info: SerializationInfo) -> str:
        context: dict[str, str] = info.context or {}
        return day.strftime(context.get("date_format", "%Y-%m-%d"))


class AccountAPI(ClientX):
    @method.patch("/me", dump_options=DumpOptions(exclude_unset=True))
    def update_profile(self, update: Annotated[ProfileUpdate, Json()]) -> Response: ...

    @method.post("/events", dump_options=DumpOptions(context={"date_format": "%d/%m/%Y"}))
    def create_event(self, event: Annotated[Event, Json()]) -> Response: ...
```

`exclude_unset` sends only the field the caller set:

```python no-check
api.update_profile(ProfileUpdate(bio="Hi"))
```

```http
PATCH /me

{
  "bio": "Hi"
}
```

Without the option, it would send every field:

```json
{
  "display_name": null,
  "bio": "Hi"
}
```

`context` reaches the model's serializer, which formats the date:

```python no-check
api.create_event(Event(name="Launch", day=datetime.date(2026, 12, 4)))
```

```http
POST /events

{
  "name": "Launch",
  "day": "04/12/2026"
}
```

The endpoint's parameters are fields too, so the `exclude_*` options leave out parameters as well as a model's fields:

- **With `exclude_unset`,** a parameter the caller didn't pass isn't sent, even with a default. `page: Annotated[int, Query()] = 1` sends no `page` unless it's passed.
- **A path parameter must always be sent,** so one with a default raises `DefinitionError` with `exclude_unset` or `exclude_defaults`, when the class is defined.

### Leaving out one value

To leave out one value, rather than every value that matches, use Pydantic's `exclude_if` on the helper, which takes `pydantic.Field`'s arguments. This one leaves `note` out when it's `None`:

```python no-check
note: Annotated[str | None, Json(exclude_if=lambda v: v is None)] = None
```

On a model's fields, use `Field(exclude_if=...)`.

## Where a helper goes

- **Put the helper in the parameter's outermost `Annotated`,** around the full type with `None` included: `Annotated[int | None, Query()]`.
- **A helper nested inside another type** raises `DefinitionError`, such as `Annotated[int, Query()] | None` or `list[Annotated[str, Query()]]`.
- **Use one helper per parameter.** If there are several, the last one wins.

Pydantic's own metadata, such as `Field(ge=1)` or `PlainSerializer`, isn't a helper. It can go anywhere in the type, where it applies as it does in a model.

To reuse an annotation, name it with a `type` alias, plain or generic:

<!-- docs_src/requests/type_aliases.py -->
```python
from typing import Annotated

from clientx import ClientX, Header, Query, Response, method

type UserId = Annotated[int, Query(alias="userId")]
type HeaderValue[T] = Annotated[T, Header()]


class PostsAPI(ClientX):
    @method.get("/posts")
    def list_posts(self, user_id: UserId, trace_id: HeaderValue[str | None] = None) -> Response: ...
```

## Validating arguments

Each call's arguments are validated against their annotations before anything is sent, and the request is built from the validated values:

<!-- docs_src/requests/validating_arguments.py -->
```python
from typing import Annotated

from clientx import ArgumentError, ClientX, Query, method


class ExampleAPI(ClientX, base_url="https://api.example.com"):
    @method.get("/users")
    def list_users(self, page: Annotated[int, Query(ge=1)] = 1) -> None: ...


with ExampleAPI() as api:
    try:
        api.list_users(page=0)
    except ArgumentError as error:
        print(error.parameter)  # page: no request was sent
```

### What's checked

- **Pydantic's lax mode,** which converts what it can: `"7"` fits an `int`, and a `dict` fits a model. The converted value is sent, so `3` for a `float` is sent as `3.0`.
- **Strict for one parameter:** give its helper `strict=True`, as in `Annotated[int, Query(strict=True)]`.
- **Constraints:** a helper's, such as `Query(ge=1)`, and Pydantic's metadata anywhere in the type.
- **Only what the call passes.** Defaults aren't validated.

### Models

- **A model is sent as its annotated type,** so a subclass's extra fields are left out. Annotate the parameter `SerializeAsAny[User]` to send them.
- **A `dict` passed for a model** is read as the model reads one. Keys go by alias, so `{"userId": 2}` fits `user_id: int = Field(alias="userId")`, and keys the model doesn't have are dropped.
  - The model's `model_config` can change both: `validate_by_name=True` takes `user_id` too, and `extra="allow"` keeps other keys.
  - A tool, though, takes a model's fields by name, as its schema lists them.

### Files and streams

Pydantic can't validate a binary file or a stream. A `File()` or `Body()` parameter whose type holds one, or `Any`, needs `SkipValidation` in its annotation, which passes the value on as it is.

`str`, `bytes`, and file tuples and lists of them are validated and need none (see [Forms and files](#forms-and-files)).

### When an argument doesn't fit

An argument that doesn't fit raises [`ArgumentError`](errors.md#argumenterror):

- **Its `parameter`** names the first one that doesn't fit.
- **Its message** lists every problem.
- **Its `__cause__`** is Pydantic's `ValidationError`.

For a union, Pydantic tries each type. The message lists how the value fails as each, under the name Pydantic gives that type: `ref.int: …; ref.str: …` for `ref: int | str`.

For a union of models, give it a discriminator. Pydantic then validates only the model the `kind` names, so the message is only about that one, rather than also saying how a cat fails as a `Dog`:

```python no-check
pet: Annotated[Cat | Dog, Field(discriminator="kind"), Json()]
```

## In a FastAPI app

The helpers are named like FastAPI's, but they do the opposite job: FastAPI's read the incoming request, and ClientX's build the outgoing one.

In a FastAPI app that calls other APIs, keep the two apart:

- Import ClientX's under another name: `from clientx import Query as ClientQuery`.
- Or use the module: `import clientx`, then `clientx.Query()`.

# Building a JSON API

A small JSON API, to show how routing, hooks, and error handlers fit together so that each handler stays a
few lines long.

## The layout

```text
my_webapps
    |-- webapp1.page.get.py
    |-- /webapp1
        |-- API.404.py
        |-- API.405.py
        |-- API.hook.late.py
        |-- /API
            |-- users.page.get.py
            |-- users.page.post.py
            |-- /users
                |-- {user_id}.page.get.py
```

Everything that makes this an API sits in three files beside the `API` directory. The handlers inside it
only deal with users.

## JSON on every response

A late hook sets the content type for the whole API, so no handler has to:

`API.hook.late.py`:

```python
def main(response):
    response.content_type = "application/json"
    return response
```

Late hooks also run on error responses, so errors are labeled as JSON too.

## Requests from other sites

An API that takes its bodies as JSON is out of reach of other sites. A form on another site can send a body
only as a form or as text, and a script there that sends JSON has to ask the browser's permission first,
which Cylinder gives no one unless a [hook answers for it](hooks.md#example-answering-a-preflight-request).
So an early hook that turns every other body away takes the place of a CSRF token:

`API.hook.early.py`:

```python
def main(request, response, abort):
    if request.method in ("POST", "PUT", "PATCH") and not request.is_json:
        abort(415)
    return response
```

That holds while a `GET` changes nothing. The
[chat example](https://github.com/plasmacan/cylinder/tree/main/examples/chat) works this way.

## Reading and listing

`users.page.get.py` handles `GET /API/users`:

```python
import json

def main(users):
    return json.dumps(list(users.values()))
```

`{user_id}.page.get.py` handles `GET /API/users/<id>`. Its name is a
[placeholder](routing.md#placeholders): it stands for any one path segment, and the segment is passed in as
`user_id`.

```python
import json

def main(user_id, abort, users):
    if user_id not in users:
        abort(404)

    return json.dumps(users[user_id])
```

Each handler returns a string, which Cylinder
[uses as the response body](handlers.md#returning-a-string-as-a-shorthand). `users` is an
[extra parameter](composition.md#extra-parameters-on-main); here it is a dictionary standing in for a
database.

Neither handler checks the shape of the URL. Nobody wrote a file for `/API/users/1/extra`, so it is a `404`
before any of this code runs.

## Creating

`users.page.post.py` handles `POST /API/users`:

```python
import json

def main(request, response, abort, users):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or "name" not in body:
        abort(400, "A JSON object with a name is required")

    user_id = str(len(users) + 1)
    users[user_id] = {"id": user_id, "name": body["name"]}

    response.status_code = 201
    response.headers["Location"] = f"/API/users/{user_id}"
    return json.dumps(users[user_id])
```

`request.get_json()` is Werkzeug's. With `silent=True` it returns `None` for a body that is not valid JSON,
which the handler turns into a `400`.

This handler serves `POST /API/users` and nothing beneath it. A `POST` to `/API/users/1` is not its
business, and the next section says what answers it.

## Refusing other methods

There is nothing to write for this. A request with a method that its URL has no file for gets a `405`, and
the `Allow` header of that response lists the methods the URL does have a file for:

| Request               | Response                        |
| --------------------- | ------------------------------- |
| `POST /API/users/1`   | `405`, `Allow: GET, HEAD`       |
| `DELETE /API/users/1` | `405`, `Allow: GET, HEAD`       |
| `PUT /API/users`      | `405`, `Allow: GET, HEAD, POST` |

The list is read from the filenames, so it cannot fall out of step with them: adding `users.page.put.py`
adds `PUT` to the header. See [When nothing matches](routing.md#when-nothing-matches).

## Errors as JSON

An error handler beside the `API` directory covers everything under `/API`. This one gives every `404` the
same shape:

`API.404.py`:

```python
import json

def main(e):
    return json.dumps({"error": e.name, "detail": e.description, "status": e.code})
```

There is one error handler file per status code, and all of them can share one function. Put the function
in a normal module:

```python
# api_errors.py
import json

def as_json(e):
    return json.dumps({"error": e.name, "detail": e.description, "status": e.code})
```

and each error handler becomes two lines:

`API.405.py`:

```python
from api_errors import as_json

def main(e):
    return as_json(e)
```

Add `API.400.py` and `API.500.py` the same way. The site outside `/API` is unaffected and keeps its HTML
error pages.

## Nested resources

A placeholder can be a directory, so one resource can sit beneath another. These files serve one post of a
user at `/API/users/<id>/posts/<id>`:

```text
            |-- /users
                |-- {user_id}.hook.early.py
                |-- /{user_id}
                    |-- /posts
                        |-- {post_id}.page.get.py
```

`{post_id}.page.get.py` receives both values:

```python
import json

def main(user_id, post_id, abort, posts):
    post = posts.get(post_id)
    if post is None or post["user"] != user_id:
        abort(404)

    return json.dumps(post)
```

`posts` is another extra parameter, passed in beside `users`.

A check that belongs to the parent goes in a hook named for it. `{user_id}.hook.early.py` runs for
`/API/users/<id>` and for every path beneath it, so no handler there has to ask whether the user exists:

```python
def main(response, user_id, abort, users):
    if user_id not in users:
        abort(404)
    return response
```

A parent in the URL is not a permission check. Whether a visitor may see a post is decided from the post
and the visitor, in the same way that the handler compares the post's user with the one in the URL.

Nesting is a choice. A flat URL such as `/API/posts/456` identifies the same post from one value, and
`/API/posts?user=1&tag=python` combines filters where a nested URL can name only one parent. Nest a
resource that only makes sense inside its parent, and give one that stands by itself a path of its own.

## Wiring it up

`cylinder_main.py` supplies the `users` store:

```python
users = {}

def app_map(request):
    return "my_webapps", "webapp1", {"users": users}
```

A dictionary shared between requests is fine for a demonstration. A real API would pass a
[database session factory](composition.md#databases-and-sqlalchemy) here, and anything shared between
threads needs the care described under [thread safety](operations.md#thread-safety).

## Trying it

```bash
curl -i -X POST -H "Content-Type: application/json" -d '{"name": "Ada"}' http://127.0.0.1:8080/API/users
curl -i http://127.0.0.1:8080/API/users
curl -i http://127.0.0.1:8080/API/users/1
curl -i http://127.0.0.1:8080/API/users/99
curl -i -X DELETE http://127.0.0.1:8080/API/users/1
```

The fourth request returns a `404` with a JSON body, and the fifth a `405` with an `Allow` header.

## Describing it

Cylinder writes no OpenAPI document from the files, and a document that you write can fall behind them.
[`cylinder check --openapi`](cli.md#an-openapi-document) holds the two together: it reports an operation
that no page serves, a page that the document leaves out, and a status that a page answers with and its
operation does not list. Serve the document with the [file server](static-files.md), as `API/openapi.json`
beside `API/openapi.json.page.get.py`, so that the check does not take its page for an operation.

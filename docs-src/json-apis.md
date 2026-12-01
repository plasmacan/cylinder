# Building a JSON API

This page builds a small JSON API. It uses nothing that the other pages have not covered; it shows how
routing, hooks, and error handlers fit together so that each handler stays a few lines long.

## The layout

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- API.404.py
        |-- API.405.py
        |-- API.lh.default.py
        |-- /API
            |-- users.ex.default.py
            |-- users.ex.get.py
            |-- users.ex.post.py
```

Everything that makes this an API sits in three files beside the `API` directory. The handlers inside it
only deal with users.

## JSON on every response

A late hook sets the content type for the whole API, so no handler has to:

`API.lh.default.py`:

```python
def main(response):
    response.content_type = "application/json"
    return response
```

Late hooks also run on error responses, so errors are labeled as JSON too.

## Reading and listing

`users.ex.get.py` handles both `GET /API/users` and `GET /API/users/<id>`. It asks for
[`remainder`](routing.md#accessing-the-remaining-path), which makes it the handler for the paths beneath
`/API/users` and gives it the part of the path after `/API/users`:

```python
import json

def main(remainder, abort, users):
    if not remainder:
        return json.dumps(list(users.values()))

    if len(remainder) > 1 or remainder[0] not in users:
        abort(404)

    return json.dumps(users[remainder[0]])
```

The handler returns a string, which Cylinder
[uses as the response body](handlers.md#returning-a-string-as-a-shorthand). `users` is an
[extra parameter](composition.md#extra-parameters-on-main); here it is a dictionary standing in for a
database.

## Creating

`users.ex.post.py` handles `POST /API/users`:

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

This handler does not ask for `remainder`, so it serves `POST /API/users` and nothing beneath it. A `POST`
to `/API/users/1` is not its business, and goes to the file in the next section.

## Refusing other methods

`users.ex.default.py` catches every method that has no file of its own. It asks for `remainder`, so it also
answers for the paths beneath `/API/users`, where `POST` is not allowed:

```python
def main(remainder, abort):
    abort(405, valid_methods=["GET", "HEAD"] if remainder else ["GET", "HEAD", "POST"])
```

Werkzeug's `405` exception takes the list of allowed methods and puts it in the `Allow` header of the error
response.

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

## Wiring it up

`cylinder_main.py` supplies the `users` store:

```python
import cylinder
import waitress

users = {}

def main():
    app = cylinder.get_app(app_map)
    waitress.serve(app, host="127.0.0.1", port=8080)

def app_map(request):
    return "my_webapps", "webapp1", {"users": users}

if __name__ == "__main__":
    main()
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

## What to notice

-   Each handler does one thing and is short enough to read at a glance.
-   Cross-cutting behavior is in the tree, where you can see what it covers: one hook for the content type,
    one error handler per status.
-   Adding `/API/orders` means adding `orders.ex.get.py`. The content type and error format already apply
    to it.
-   Each kind of resource gets a path of its own. The orders of one user are `/API/orders?user=1`, not
    `/API/users/1/orders`. See [Keep URLs flat](routing.md#keep-urls-flat).
-   Protecting the API takes one more file, an
    [early hook](hooks.md#example-protecting-a-section-of-a-site) named `API.eh.default.py`.

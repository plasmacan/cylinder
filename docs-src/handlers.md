# Handlers

A handler is a Python function named `main()` in a file that [routing](routing.md) has matched to the
request. There is no base class, no decorator, and no registration step.

## The request and response objects

The most important object passed to a handler is `response`:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

`response` is an empty
[Werkzeug Response](https://werkzeug.palletsprojects.com/en/stable/wrappers/#werkzeug.wrappers.Response)
that Cylinder creates before calling your handler. You fill it in and return it:

-   `response.data` for the body
-   `response.status_code` for the HTTP status
-   `response.content_type` for the content type
-   `response.headers[...]` for headers
-   `response.set_cookie(...)` for cookies

To read the incoming request, ask for `request` as well:

```python
def main(request, response):
    response.data = f"Hello {request.user_agent}!"
    return response
```

`request` is the matching
[Werkzeug Request](https://werkzeug.palletsprojects.com/en/stable/wrappers/#werkzeug.wrappers.Request), so
headers, query parameters, form data, cookies, uploaded files, and JSON bodies are all available exactly as
Werkzeug documents them. Cylinder does not wrap or rename anything, so the Werkzeug documentation is your
documentation.

## Returning a string as a shorthand

When all a handler needs to do is set the response body, it can return the body itself as a `str` or
`bytes`. Cylinder assigns it to `response.data` for you. These two handlers are equivalent:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

```python
def main():
    return "Hello World!"
```

The shorthand only sets the body. Anything already set on the response is kept, including the status,
headers, cookies, and content type, so you can combine the two:

```python
def main(response):
    response.content_type = "text/html; charset=utf-8"
    return "<h1>Hello World!</h1>"
```

This works in page handlers, hooks, and error handlers, for a `str` or `bytes`. Otherwise `main()` returns
the [response itself](#one-response-for-the-whole-request).

## Handler parameters

A handler names the things it needs as parameters, and Cylinder passes them in by name. The order does not
matter, and no parameter is required. A parameter after a `*` is passed in too, and one that takes whatever
is left over, such as `*args` or `**kwargs`, is passed nothing.

```python
def main(request, response, logger, abort):
    logger.info("Saying hello to %s", request.user_agent)
    response.data = f"Hello {request.user_agent}!"
    return response
```

The built-in parameters are:

| Parameter    | What it is                                                                                     |
| ------------ | ---------------------------------------------------------------------------------------------- |
| `response`   | The Werkzeug `Response` to fill in and return                                                  |
| `request`    | The Werkzeug `Request` for this request                                                        |
| `logger`     | A logger whose records carry the request ID. See [logging](operations.md#logging)              |
| `abort`      | Stops the request with an HTTP error or a redirect. See [errors](errors.md#abort)              |
| `remainder`  | The URL path segments left over after the handler's file was matched. See [routing][rem]       |
| `e`          | The exception being handled, in an error handler or a late hook after one. Otherwise `None`    |
| `request_id` | The ID that the log records of the request carry. See [request IDs](operations.md#request-ids) |

[rem]: routing.md#accessing-the-remaining-path

A [placeholder](routing.md#placeholders) in the path of a file adds a parameter of its own. For
`/users/123`, the handler `users/{user_id}.page.get.py` can ask for `user_id` and receives `"123"`. So can
every hook and error handler that runs for that request.

No parameter affects routing. Which paths a handler serves is decided by its filename, and what it asks for
only decides what it is given. See [Dynamic paths](routing.md#dynamic-paths).

Your application can add its own parameters, such as a database session factory or a template renderer.
[Composing an application](composition.md#extra-parameters-on-main) shows how.

### A parameter that only some requests have

A parameter that is only sometimes available, such as an extra parameter that only some of your webapps
provide, takes a default value. Cylinder uses the default when it has nothing to pass:

```python
def main(response, render_template=None):
    ...
```

### Decorators

Parameters are matched by name, and a decorator normally hides the names of the function it wraps. If you
decorate `main()`, build the decorator with
[`functools.wraps`](https://docs.python.org/3/library/functools.html#functools.wraps) so that Cylinder can
still see them.

### Type hints

Type hints are optional, and they make editors much more helpful. Annotate `request` and `response` with
Werkzeug's types to get autocomplete and inline documentation:

```python
from werkzeug.wrappers import Request, Response

def main(request: Request, response: Response):
    response.data = request.path
    return response
```

## Async handlers

`main()` can also be an `async def`. A plain function is simpler, and it is what this guide uses.
[Async and ASGI](async.md) says when to choose one, and what changes with it.

## What belongs at the top of a handler file

A handler file is an ordinary Python module, so it can contain imports, constants, and helper functions
alongside `main()`.

Cylinder runs a handler file afresh for every request that uses it, which is what lets you edit a page and
see the change on the next request, with no restart. It compiles a file only when the file changes. So a
handler file is like a script that runs for each request, more than like a module that is imported once:

-   **The top of the file holds imports, constants, and helper functions.** What lives longer than one
    request, such as a cache, a connection pool, a SQLAlchemy model, or a class whose objects are stored,
    goes in a normal module that the handler imports, or is made in `cylinder_main.py` and passed in
    through [`app_map()`](composition.md#extra-parameters-on-main).
-   **For the path of the file, use `__file__`.** `__name__` can have a number after the path.
-   **A file runs when its turn comes, from its first line.** The top of a page handler does not run until
    the early hooks have let the request in, so nothing in the file runs for a request that a hook turned
    away. An error at the top, such as a syntax error or an import that fails, is answered like
    [one in `main()`](errors.md#cylinder-always-answers).

Modules that a handler imports are loaded once and cached by Python in the usual way. Editing
`users.page.get.py` takes effect on the next request; editing a `models.py` that it imports requires a
restart. [Operations](operations.md#reloading-and-restarts) has the full list, and shows how to have the
restart done for you during development.

## Two rules of a request

Two rules keep what a request does easy to follow, however large the codebase grows. The second also keeps
a site from doing any work on a request that it has not let in.

### One response for the whole request

Cylinder creates one `response` for the request and passes that same object through hooks, page handlers,
and error handlers, until an error [takes its place](errors.md#what-survives-an-abort). Each of them
changes that object and returns it, or returns a `str` or `bytes` for Cylinder to put on it as the body:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

So nothing that a hook does is lost: a security header or a cookie that it sets is on the response that is
sent, whatever the page handler does after it.

### Only a page handler reads the request body

A page handler can read the body of a request. Everywhere else the request is in Werkzeug's
[shallow](https://werkzeug.palletsprojects.com/en/stable/wrappers/#werkzeug.wrappers.Request.shallow) mode:
in `app_map()`, in early and late [hooks](hooks.md), and in
[error handlers](errors.md#error-handler-files). Code there cannot read the body through `request.data`,
`request.form`, `request.files`, `request.get_json()`, or `request.stream` unless it
[says so first](#when-a-hook-or-an-error-handler-needs-the-body). `request.get_json()` looks at the
`Content-Type` first: for a body that is not JSON it reads nothing, and raises a `415`, or returns `None`
with `silent=True`.

Headers, cookies, query parameters, the method, the host, and the path are available everywhere.

The rule does two things:

-   **Nothing is done with a body unless the request was let in.** Early hooks are where a site decides who
    may go on, and everything such a check needs is in the head of the request: a session cookie, a token
    in a header, the path. The body is the part whose size and shape a stranger chooses, and reading it is
    work: a form is decoded, JSON is built into objects, an upload is written to a temporary file. A
    request that an early hook turns away has had none of that done for it, by the hooks on the way in or
    by the error handler and the late hooks that answer it.
-   **The page handler gets the body whole.** A body can be read from the connection once. A hook that read
    `request.stream`, or parsed a form that the page handler wanted as bytes, would leave the handler with
    an empty body, and nothing in the handler's file would say why. With the rule, the code that reads a
    body is the code that says it does.

The rule is about what your code does with a body, not about receiving it. A WSGI server may take in the
whole body before it calls the app, as Waitress does, so a limit on its size belongs in the server or the
proxy. See [Request size](security.md#request-size).

#### When a hook or an error handler needs the body

Most checks do not need it. A token that a script sends can go in a header such as `X-CSRF-Token`, and an
early hook can read every header.

A check that does need the body, such as a CSRF token in a form field, opts in by setting
`request.shallow = False`. Put that line after the checks that need no body, so that only a visitor who has
passed them reaches it:

```python
# account.hook.early.py
import hmac

def main(request, response, abort, session):
    if "user" not in session:
        abort(302, "/login")
    if request.method == "POST":
        request.shallow = False  # this visitor is signed in, so the form may be read
        sent = request.form.get("csrf_token", "")
        if not hmac.compare_digest(sent.encode(), session["csrf_token"].encode()):
            abort(403)
    return response
```

`session` is the [extra parameter](composition.md#sessions) that holds the visitor's session, and the token
is one that the site put there when it built the form. A few details:

-   **The opt-in lasts for one file.** Cylinder puts the request back into shallow mode before each hook
    and each error handler runs, so every file that reads the body says so itself. An error handler or a
    late hook opts in with the same line.
-   **What was read is kept.** Werkzeug keeps what `request.form`, `request.get_json()`, and
    `request.get_data()` returned. Code that runs later is given the same values without opting in, because
    nothing is read again. That covers the page handler after a hook that opted in, and an error handler or
    a late hook after a page handler that read the body. An error handler that cannot count on that,
    because the page handler may abort before it reads, opts in itself.
-   **Parsing a form uses the body up.** Once `request.form` or `request.files` has parsed a form,
    `request.get_data()` returns nothing, in the hook and in the page handler alike. A page that needs the
    bytes as they were sent, to check the signature of a webhook for example, cannot sit beneath a hook
    that parses the form. `request.get_json()` keeps the bytes.

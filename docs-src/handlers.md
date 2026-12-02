# Handlers

A handler is a Python function named `main()` in a file that [routing](routing.md) has matched to the
request. There is no base class, no decorator, and no registration step. This page covers what a handler
receives, what it returns, and the few rules Cylinder enforces.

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

This works in page handlers, hooks, and error handlers. A hook that returns a string replaces the body,
which is rarely what a hook is for.

Only `str` and `bytes` are accepted. Returning anything else is an error, described under
[the rules](#handlers-must-return-the-same-response-object) below.

## Handler parameters

A handler names the things it needs as parameters, and Cylinder passes them in by name. The order does not
matter, and no parameter is required.

```python
def main(request, response, logger, abort):
    logger.info("Saying hello to %s", request.user_agent)
    response.data = f"Hello {request.user_agent}!"
    return response
```

The built-in parameters are:

| Parameter   | What it is                                                                                  |
| ----------- | ------------------------------------------------------------------------------------------- |
| `response`  | The Werkzeug `Response` to fill in and return                                               |
| `request`   | The Werkzeug `Request` for this request                                                     |
| `logger`    | A logger whose records carry the request ID. See [logging](operations.md#logging)           |
| `abort`     | Stops the request with an HTTP error or a redirect. See [errors](errors.md#abort)           |
| `remainder` | The URL path segments left over after the handler's file was matched. See [routing][rem]    |
| `e`         | The exception being handled, in an error handler or a late hook after one. Otherwise `None` |

[rem]: routing.md#accessing-the-remaining-path

A [placeholder](routing.md#placeholders) in the path of a file adds a parameter of its own. For
`/users/123`, the handler `users/{user_id}.page.get.py` can ask for `user_id` and receives `"123"`. So can
every hook and error handler that runs for that request.

No parameter affects routing. Which paths a handler serves is decided by its filename, and what it asks for
only decides what it is given. See [Dynamic paths](routing.md#dynamic-paths).

Your application can add its own parameters, such as a database session factory or a template renderer.
[Composing an application](composition.md#extra-parameters-on-main) shows how.

### Asking for something that is not there

Asking for a parameter that does not exist is an error. For example, asking for `req` when the parameter is
named `request`:

```python
def main(req, response):
    ...
```

raises a `TypeError` that names the function, its file, the parameter, and the parameters that are
available. In a handler or hook that becomes a `500` response, so a typo shows up the first time the page
is requested.

If a parameter is only sometimes available, such as an extra parameter that only some of your webapps
provide, give it a default value. Cylinder uses the default when it has nothing to pass:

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

## What belongs at the top of a handler file

A handler file is an ordinary Python module, so it can contain imports, constants, and helper functions
alongside `main()`.

There is one thing to know. Cylinder loads handler files at request time, which is what lets you edit a
page and see the change without restarting. It also means each handler file is executed again on every
request that uses it. Cylinder compiles a file only when it changes, but it runs the file every time. A
handler file behaves more like a script that runs per request than like a normal imported module, and that
has consequences for code outside `main()`:

-   **Module-level state does not persist.** A counter, cache, or connection pool defined at the top of a
    handler file is created again for each request, so it never accumulates anything.
-   **Code that must only run once will misbehave.** Declaring a SQLAlchemy model in a handler file is a
    common example: the second request raises an error because the table is already defined.
-   **A class is built again for each request.** A dataclass, or any other class, can be defined in a
    handler file, and is a new class every time the file runs. Building one takes time: where it was
    measured, a dataclass with three fields took about 160 microseconds to build, which is longer than a
    small page took to serve on Linux. An object that outlives its request, in a cache or a session, is not
    an instance of the class that the next request builds.
-   **Python can find a handler file by name only while its top-level code runs.** For that long the file
    is in `sys.modules` under its `__name__`, as a module that is being imported is. That is when
    `dataclasses` looks there, to read an annotation that is a string. Code in `main()` that looks up the
    module of a class does not find it: `pickle` cannot store an object of a class from a handler file, and
    `typing.get_type_hints()` cannot resolve a name that the file defines.
-   **`__name__` is the path of the file, and can have a number after it.** Each request runs a file as a
    module of its own, and each module needs a name that no other has. So while another request is running
    the top-level code of the same file, the name is the path with a number after it, such as
    `users.page.get.py#2`. Neither request waits for the other. For the path, use `__file__`.

Keep the top of a handler file to imports, constants, and helper functions. Anything that must live longer
than one request belongs in a normal module that the handler imports, or in an object created in
`cylinder_main.py` and passed in through [`app_map()`](composition.md#extra-parameters-on-main). So does a
class that is costly to build, or whose objects are stored.

Modules that a handler imports are loaded once and cached by Python in the usual way. Editing
`users.page.get.py` takes effect on the next request; editing a `models.py` that it imports requires a
restart. [Operations](operations.md#reloading-and-restarts) has the full list, and shows how to have the
restart done for you during development.

## The rules Cylinder enforces

Cylinder includes two small safeguards. Both exist to prevent a class of bug that is hard to track down
once it is in a large codebase.

### Handlers must return the same response object

Cylinder creates one `response` for the request and passes that same object through hooks, page handlers,
and error handlers. Your code must modify that object and return it, or return a `str` or `bytes` body for
Cylinder to put on it. It must not create and return a different response object.

This is correct:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

This is not:

```python
from werkzeug.wrappers import Response

def main(response):
    return Response("Hello World!")
```

If a handler returns a different response object, Cylinder raises:

```text
ValueError: must return the response passed in, or a str or bytes to use as its body; got a different Response
```

The same error is raised for any other return value, and names its type. Forgetting the `return` statement
is the most common cause, which reports `got NoneType`.

The reason for the rule: a hook that sets a security header or a cookie would be silently undone by a
handler that swapped in a fresh response. With one shared object, nothing a hook does can be lost by
accident.

### Request bodies cannot be read in early hooks

During `app_map()` and [early hooks](hooks.md), the request is in Werkzeug's
[shallow](https://werkzeug.palletsprojects.com/en/stable/wrappers/#werkzeug.wrappers.Request.shallow) mode.
Code in those stages cannot read the request body through `request.data`, `request.form`,
`request.get_json()`, or `request.stream`.

A request body can only be read once. Without this rule, a shared hook could consume it before the page
handler had a chance to, and the handler would see an empty body.

Headers, cookies, query parameters, the method, the host, and the path are all still available in
`app_map()` and early hooks. Read the body in the page handler.

If an early hook really does need the body, it can opt out:

```python
def main(request, response):
    request.shallow = False
    payload = request.get_json()
    return response
```

Werkzeug caches the parsed result, so the page handler can still call `request.get_json()` afterwards.

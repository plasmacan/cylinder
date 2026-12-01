---
name: cylinder
description: >-
    Build, modify, and debug web applications that use Cylinder, the Python WSGI framework from Plasma with
    file-based routing on top of Werkzeug. Use when a project imports `cylinder`, calls
    `cylinder.get_app()`, has an `app_map()` function, or contains handler files named like
    `name.ex.get.py`, `name.eh.default.py`, `name.lh.get.py`, or `name.404.py`.
---

# Cylinder

Cylinder is a small WSGI framework built on Werkzeug. Its one opinion is that a URL is handled by the file
whose path matches it. There is no route table and there are no decorators. To add a page, add a file. To
find the code for a URL, open the file at that path.

This file holds what you need for most tasks. The [references](#references) at the end are the framework's
own documentation pages as raw Markdown. Fetch one only when a task needs that detail.

## Project layout

```text
my_project
    |-- cylinder_main.py              creates the app; defines app_map()
    |-- /templates                    keep non-public files outside the webapp directory
    |-- /my_webapps
        |-- webapp1.ex.get.py         GET /
        |-- webapp1.404.py            every 404 on the site
        |-- webapp1.lh.default.py     late hook for the whole site
        |-- /webapp1
            |-- logo.png              static file at /logo.png
            |-- admin.eh.default.py   early hook for /admin and below
            |-- /foo
                |-- bar.ex.get.py     GET /foo/bar
                |-- bar.ex.post.py    POST /foo/bar
```

`cylinder_main.py`:

```python
import cylinder
import waitress

def app_map(request):
    # (directory that holds the webapps, webapp name, optional dict of extra handler parameters)
    return "my_webapps", "webapp1", {"config": config}

app = cylinder.get_app(app_map)

if __name__ == "__main__":
    waitress.serve(app, host="127.0.0.1", port=8080)
```

## Filenames

A handler file is named `<name>.<kind>.<method>.py`.

-   `<name>` is the last URL path segment. Files for the site root use the webapp's name and sit beside the
    webapp's directory. The file for `/foo/bar` is `bar.*` inside the `foo` directory.
-   `<kind>` is `ex` (page handler), `eh` (early hook), or `lh` (late hook).
-   `<method>` is the HTTP method in lowercase, or `default` for any method without its own file.
-   `<name>.<status>.py`, such as `webapp1.404.py`, is an error handler for that status code.
-   Any other file in the webapp directory is a static file.

There are no `index` files. `/foo` is handled by `foo.ex.get.py`, and pages beneath it live in a `foo`
directory next to that file.

## Handlers

Every handler, hook, and error handler is a function named `main()`. It receives the parameters it names,
matched by name, in any order.

```python
def main(request, response, remainder, abort, logger):
    if remainder:
        abort(404)
    logger.info("serving %s", request.path)
    response.headers["Cache-Control"] = "no-store"
    response.data = "Hello"
    return response
```

| Parameter   | Value                                                                            |
| ----------- | -------------------------------------------------------------------------------- |
| `request`   | Werkzeug `Request`                                                               |
| `response`  | Werkzeug `Response` to modify and return                                         |
| `abort`     | `abort(404)`, `abort(400, "description")`, `abort(302, "/login")` for a redirect |
| `logger`    | Logger whose records carry the request ID                                        |
| `remainder` | List of path segments after the handler's own path: `/users/123` gives `["123"]` |
| `e`         | Exception in an error handler or in a late hook after one; otherwise `None`      |
| extras      | Any key of the dictionary that `app_map()` returns as its third value            |

A handler returns the `response` it was given, or a `str` or `bytes` to use as the body.

## Rules to follow

1.  **Return the response you were given, or a `str` or `bytes`.** Never construct and return a new
    `Response`. Never fall off the end of `main()` without returning. Use one style throughout a project:
    match the handlers already there, and in a new project set fields on `response` and return it.
2.  **Only ask for parameters that exist.** An unknown parameter name raises `TypeError`. Give optional
    parameters a default value.
3.  **Check `remainder`.** A handler answers for every path beneath its own that has no closer file. A
    handler that takes no dynamic segments should start with `if remainder: abort(404)`.
4.  **Keep handler files stateless.** A handler file is executed again on every request, so module-level
    caches, counters, connection pools, and SQLAlchemy models do not belong in one. Put them in a normal
    module, or create them in `cylinder_main.py` and pass them through `app_map()`.
5.  **Do not read the request body in `app_map()` or an early hook.** The request is in Werkzeug's shallow
    mode there. Read `request.form`, `request.data`, and `request.get_json()` in the page handler.
6.  **Hooks do not chain.** Only the most specific early hook and the most specific late hook run. A hook
    deeper in the tree replaces a shallower one, so it must repeat any check that still has to apply. Name
    hooks that enforce something `.default` so they cover every HTTP method.
7.  **Headers and cookies survive `abort()`.** An error or redirect replaces the status and body, and keeps
    headers and cookies set earlier. Set success-only headers such as `Cache-Control: public` after the
    last point where the handler might abort. A late hook runs on errors and redirects too, so check
    `response.status_code` there; for static files accept `200`, `206`, and `304`.
8.  **Keep non-public files out of the webapp directory.** Everything in it is served, except paths with a
    segment starting with `.` and filenames containing `.py`. Templates, databases, and configuration go
    beside it.
9.  **Match the case of the URL.** Matching is case-sensitive on every operating system.

## Matching, in brief

-   A deeper path wins over a shallower one. At the same path, the exact method wins over `default`.
-   If no file exists for a URL, the nearest handler above it runs and receives the rest in `remainder`.
-   If no page handler matches at all, the response is `501`.
-   `HEAD` runs the `.get` files and the body is dropped, so do not add `.head` files by default.
-   For an error, the most specific `<name>.<status>.py` runs, then the late hook.

## Common tasks

**Add a page.** Create `<dir>/<name>.ex.get.py` with a `main()`. No restart is needed for handler, hook, or
error handler files. Changes to `cylinder_main.py` or to imported modules need a restart.

**Share an object with handlers.** Create it once in `cylinder_main.py`, add it to the dictionary returned
by `app_map()`, and name it as a parameter in the handlers that need it.

**Protect a section.** Add `<section>.eh.default.py` beside the section's directory and call `abort(401)`
or `abort(302, "/login")` in it.

**Return JSON.** Set `response.content_type = "application/json"` and return `json.dumps(...)`. For an API,
set the content type once in `<api>.lh.default.py`.

**Customize an error page.** Add `<name>.<status>.py`. Its `response` already has the status. Use `e.code`,
`e.name`, and `e.description`. For `500`, the original exception is `e.original_exception`.

**Release a resource after the request.** Call `response.call_on_close(function)`.

**Test.** `client = cylinder.get_app(app_map).test_client()`, then `client.get("/path")`. Run tests from
the directory that contains the webapps directory.

## Working in a large project

-   **Find a URL's handler by building its path.** Do not search for it. `/store/account/orders/12` is
    handled by the deepest of `store/account/orders/12.ex.get.py`, `store/account/orders.ex.get.py`, and so
    on upward, that exists. Check with a directory listing.
-   **Find what else runs for a URL by listing the directories above it.** Files with `.eh.` or `.lh.` in
    the name are hooks, and files named for a status code are error handlers. The closest one applies.
-   **Read only the handler and what its signature names.** Every dependency is a parameter. Extras come
    from `app_map()` in `cylinder_main.py`.
-   **Put logic in ordinary packages, and keep handlers thin.** A handler reads the request, calls the
    application's code, and builds the response. Handlers cannot import each other.
-   **Restart after editing an imported module.** Only handler, hook, and error handler files are reloaded
    per request. A development reloader can do the restart; see "Restarting automatically during
    development" in the operations reference.

## Debugging

| Symptom                                         | Likely cause                                                |
| ----------------------------------------------- | ----------------------------------------------------------- |
| `501` for every request                         | Wrong working directory, wrong `site_dir`, or wrong case    |
| `501` for one method                            | No file for that method and no `.default` above it          |
| Unknown URLs return `200`                       | A handler above them does not check `remainder`             |
| `500` with "must return the response passed in" | Missing `return`, or a new `Response` was returned          |
| `500` with "asks for the parameter"             | Misspelled parameter, or an extra not provided by `app_map` |
| An error page is cached or has a stray header   | The header was set before `abort()`, and headers are kept   |
| A root hook stopped running for one section     | A more specific hook replaced it                            |
| A module-level cache is always empty            | It is in a handler file, which runs on every request        |
| An edit has no effect                           | The file is an imported module; restart the process         |

## References

Each reference is one page of the documentation as raw Markdown. Fetch only the one the task needs.

-   A first app, built step by step: <https://plasmacan.github.io/cylinder/_sources/quickstart.md.txt>
-   Matching rules, static files, `remainder`:
    <https://plasmacan.github.io/cylinder/_sources/routing.md.txt>
-   Parameters, return values, the enforced rules:
    <https://plasmacan.github.io/cylinder/_sources/handlers.md.txt>
-   Early and late hooks, an authentication example:
    <https://plasmacan.github.io/cylinder/_sources/hooks.md.txt>
-   `abort()`, error handlers, redirects: <https://plasmacan.github.io/cylinder/_sources/errors.md.txt>
-   Templates, databases, sessions, cleanup:
    <https://plasmacan.github.io/cylinder/_sources/composition.md.txt>
-   A complete JSON API: <https://plasmacan.github.io/cylinder/_sources/json-apis.md.txt>
-   Laying out a large project: <https://plasmacan.github.io/cylinder/_sources/large-applications.md.txt>
-   The test client and pytest: <https://plasmacan.github.io/cylinder/_sources/testing.md.txt>
-   Logging, streaming, threads, deployment, running under ASGI:
    <https://plasmacan.github.io/cylinder/_sources/operations.md.txt>
-   Every filename, parameter, and option in tables:
    <https://plasmacan.github.io/cylinder/_sources/reference.md.txt>
-   A pre-deployment checklist: <https://plasmacan.github.io/cylinder/_sources/security.md.txt>
-   What changed between versions: <https://plasmacan.github.io/cylinder/_sources/changelog.md.txt>

Links inside those pages such as `routing.md#static-files` refer to the other pages in this list.

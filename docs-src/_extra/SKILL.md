---
name: cylinder
description: >-
    Build, modify, and debug web applications that use Cylinder, the Python WSGI framework from Plasma with
    file-based routing on top of Werkzeug. Use when a project imports `cylinder`, calls
    `cylinder.get_app()`, has an `app_map()` function, or contains handler files named like
    `name.page.get.py`, `name.hook.early.py`, `name.hook.late.py`, or `name.404.py`.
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
    |-- cylinder_main.py                    creates the app; defines app_map()
    |-- /templates                          keep non-public files outside the webapp directory
    |-- /my_webapps
        |-- webapp1.page.get.py             GET /
        |-- webapp1.404.py                  every 404 on the site
        |-- webapp1.hook.late.py            late hook for the whole site
        |-- /webapp1
            |-- assets.tree.get.py          serves the files under /assets (one line; see rule 8)
            |-- /assets
                |-- logo.png                GET /assets/logo.png
            |-- admin.hook.early.py         early hook for /admin and below
            |-- /foo
                |-- bar.page.get.py         GET /foo/bar
                |-- bar.page.post.py        POST /foo/bar
            |-- /users
                |-- {user_id}.page.get.py   GET /users/123, with user_id="123"
```

`cylinder_main.py`:

```python
import cylinder
import waitress

def app_map(request):
    # (directory that holds the webapps, webapp name, optional dict of extra handler parameters)
    # the webapp name is one name and never a path: directories go into the first value
    return "my_webapps", "webapp1", {"config": config}

app = cylinder.get_app(app_map)

if __name__ == "__main__":
    waitress.serve(app, host="127.0.0.1", port=8080)
```

## Filenames

A page handler file is named `<name>.<kind>.<method>.py`.

-   `<name>` is the last URL path segment. Files for the site root use the webapp's name and sit beside the
    webapp's directory. The file for `/foo/bar` is `bar.*` inside the `foo` directory.
-   A `<name>` in braces, such as `{user_id}`, is a placeholder. It stands for any one segment, as a file
    or as a directory, and the segment is passed to `main()` as the parameter `user_id`.
-   `<kind>` is `page` (page handler for its own path) or `tree` (page handler for its own path and every
    path beneath it).
-   `<method>` is the HTTP method in lowercase, or `default` for any method without its own file.
-   `<name>.hook.early.py` is an early hook and `<name>.hook.late.py` a late hook, for the path `<name>`
    and every path beneath it. A hook has no method in its name. The older form `<name>.early.<method>.py`
    is an error.
-   `<name>.<status>.py`, such as `webapp1.404.py`, is an error handler for that status code.
-   Any other file is sent only where a page handler serves files (rule 8). Otherwise its URL is a `404`.

There are no `index` files. `/foo` is handled by `foo.page.get.py`, and pages beneath it live in a `foo`
directory next to that file.

## Handlers

Every handler, hook, and error handler is a function named `main()`. It receives the parameters it names,
matched by name, in any order.

```python
def main(request, response, abort, logger):
    if "id" not in request.args:
        abort(400, "The id parameter is required")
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
| `remainder` | List of path segments after the handler's own path; `[]` unless it is a `.tree.` |
| placeholder | The segment a `{name}` on the path stood for, as a `str`: `user_id` is `"123"`   |
| `e`         | Exception in an error handler or in a late hook after one; otherwise `None`      |
| extras      | Any key of the dictionary that `app_map()` returns as its third value            |

A handler returns the `response` it was given, or a `str` or `bytes` to use as the body.

## Rules to follow

1.  **Return the response you were given, or a `str` or `bytes`.** Never construct and return a new
    `Response`. Never fall off the end of `main()` without returning. Use one style throughout a project:
    match the handlers already there, and in a new project set fields on `response` and return it.
2.  **Only ask for parameters that exist.** An unknown parameter name raises `TypeError`. Give optional
    parameters a default value.
3.  **Put the dynamic part of a URL in a filename.** For one segment, use a placeholder:
    `users/{user_id}.page.get.py` serves `/users/123` and nothing deeper, so unknown URLs get a `404`
    without any code. The value is a string from the client, so check it. For a path of any depth, use
    `<name>.tree.<method>.py`, which serves every path beneath it that has no closer handler and must
    `abort(404)` for the ones it does not want. No parameter affects routing: asking for `remainder` in an
    `.page.` handler does nothing.
4.  **Keep handler files stateless.** A handler file is executed again on every request, so module-level
    caches, counters, connection pools, and SQLAlchemy models do not belong in one. Put them in a normal
    module, or create them in `cylinder_main.py` and pass them through `app_map()`. A class defined in one
    is built again on every request and cannot be pickled, so a class whose objects are stored goes in a
    normal module too.
5.  **Read the request body in a page handler only.** In `app_map()`, in early and late hooks, and in error
    handlers, the request is in Werkzeug's shallow mode, and reading `request.form`, `request.data`,
    `request.files`, or `request.get_json()` there is a `500`. A hook that has to read it, as a CSRF check
    on a form field does, sets `request.shallow = False` first, after its checks that need no body. An
    error handler or a late hook can use what the page handler already read, and sets the same line to read
    anything else.
6.  **Every hook on the path runs.** Early hooks run from the site root down to the URL, and late hooks
    from the URL back up, so a hook for a section adds to the hooks above it and never replaces them. Do
    not repeat a parent hook's check in a child hook. A hook is named `<name>.hook.early.py` or
    `<name>.hook.late.py`, with no HTTP method: it runs for every method, and checks `request.method`
    itself if it treats one differently.
7.  **Headers and cookies survive `abort()`.** An error or redirect replaces the status and body, and keeps
    headers and cookies set earlier. Set success-only headers such as `Cache-Control: public` after the
    last point where the handler might abort. A late hook runs on errors and redirects too, so check
    `response.status_code` there; for static files accept `200`, `206`, and `304`.
8.  **A file is public only where a handler serves it.** To serve the files in a directory, write
    `<dir>.tree.get.py` beside it with the one line `from cylinder import static_file as main`. To serve
    one file, write `<filename>.page.get.py` beside it with the same line. Give files for the browser a
    directory of their own, such as `assets`, and do not serve the whole site unless asked. Python files,
    hidden paths, and links are never sent. Templates, databases, and configuration go beside the webapp
    directory, not in it. To set headers on files, call `static_file(request, response, abort)` from a
    `main()` of your own and change the response it returns.
9.  **Match the case and the spelling of the URL.** Matching is case-sensitive on every operating system,
    and a page is served at one URL only. Link to `/about`, never `/about/`: a slash at the end, a slash
    too many, a `.` or `..` segment, or a backslash makes a URL one that no page serves.

## Matching, in brief

-   A deeper path wins over a shallower one. At the same path, the exact method wins over `default`.
-   A segment matches a file or directory named for it. If there is none, it matches the placeholder in
    that directory. A name always wins over a placeholder, and a directory can hold only one placeholder.
-   If no file exists for a URL, the nearest `.tree.` handler above it runs and receives the rest of the
    path in `remainder`. A `.page.` handler is passed over.
-   If no page handler serves the request, the response is `404` when the URL has no page for any method,
    and `405` with an `Allow` header when it has one for other methods. Do not write a `.default` file to
    send a `405`. The early hook still runs first.
-   `HEAD` runs the `.get` files and the body is dropped, so do not add `.head` files by default.
-   Every early hook from the site root down to the URL runs, then the page, then every late hook from the
    URL back up. An `abort()` in an early hook skips the rest of the early hooks and the page.
-   For an error, the most specific `<name>.<status>.py` runs, then the late hooks.

## Common tasks

**Add a page.** Create `<dir>/<name>.page.get.py` with a `main()`. No restart is needed for handler, hook,
or error handler files. Changes to `cylinder_main.py` or to imported modules need a restart.

**Add a URL with a dynamic part.** For `/users/123`, create `users/{user_id}.page.get.py` and ask for
`user_id` in `main()`. For `/users/123/posts`, create `users/{user_id}/posts.page.get.py`. Use the
placeholder name that is already in the directory: a second one with another name is an error. A name must
be a Python identifier, and must not be the name of another parameter such as `request`.

**Choose URLs for an API.** Nest a resource that only makes sense inside its parent, as in
`/users/123/posts/456`, and give one that stands by itself a path of its own, as in `/posts/456`, with
filters in the query string. A parent in the URL is not a permission check.

**Share an object with handlers.** Create it once in `cylinder_main.py`, add it to the dictionary returned
by `app_map()`, and name it as a parameter in the handlers that need it.

**Protect a section.** Add `<section>.hook.early.py` beside the section's directory and call `abort(401)`
or `abort(302, "/login")` in it.

**Redirect.** `abort(302, "/path")`. Never pass a value from the request as the location unchecked: a
location that starts with `//` or `/\` leaves the site. Encode `request.path` with `urllib.parse.quote()`
before putting it in a location.

**Return JSON.** Set `response.content_type = "application/json"` and return `json.dumps(...)`. For an API,
set the content type once in `<api>.hook.late.py`.

**Customize an error page.** Add `<name>.<status>.py`. Its `response` already has the status. Use `e.code`,
`e.name`, and `e.description`. For `500`, the original exception is `e.original_exception`. Cylinder has
already logged its traceback, so a `500` handler does not log it again.

**Release a resource after the request.** Call `response.call_on_close(function)`.

**Test.** `client = cylinder.get_app(app_map).test_client()`, then `client.get("/path")`. Run tests from
the directory that contains the webapps directory.

## Working in a large project

-   **Find a URL's handler by building its path.** Do not search for it. `/store/account/orders/12` is
    handled by `store/account/orders/12.page.get.py`, or by the placeholder in that directory, such as
    `{order_id}.page.get.py`. Check with a directory listing. If neither exists, the nearest `.tree.` file
    upward handles it.
-   **Find what else runs for a URL by listing the directories above it.** Files with `.hook.` in the name
    are hooks, and files named for a status code are error handlers. Every hook applies; of the error
    handlers, the closest one does.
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
| `404` for every request                         | Wrong working directory, wrong `site_dir`, or wrong case    |
| `404` for a URL that ends in a slash            | A page is served without one: request `/about`              |
| `405` for one method                            | No file for that method; `Allow` lists the ones with a file |
| `404` for a dynamic path such as `/users/123`   | No `users/{user_id}.page.get.py`, or a file is named `123`  |
| `404` beneath a handler after an upgrade        | It asks for `remainder` but is not named `.tree.`           |
| Unknown URLs return `200`                       | A `.tree.` handler above them does not check `remainder`    |
| `500` with "more than one placeholder"          | Two different `{names}` in one directory                    |
| `500` with "has the name of another parameter"  | A placeholder named like a built-in or `app_map()` extra    |
| `500` with "must return the response passed in" | Missing `return`, or a new `Response` was returned          |
| `500` with "asks for the parameter"             | Misspelled parameter, or an extra not provided by `app_map` |
| `500` with "shallow=True"                       | The body was read outside a page handler; see rule 5        |
| An error page is cached or has a stray header   | The header was set before `abort()`, and headers are kept   |
| `500` with "is named for a method"              | A hook has its old name; name it `<name>.hook.early.py`     |
| A file that exists is passed over               | It is a symbolic link, or below one; links are not followed |
| `404` for an image, stylesheet, or script       | No handler serves files there; see rule 8                   |
| A module-level cache is always empty            | It is in a handler file, which runs on every request        |
| An edit has no effect                           | The file is an imported module; restart the process         |

## References

Each reference is one page of the documentation as raw Markdown. Fetch only the one the task needs.

-   A first app, built step by step: <https://plasmacan.github.io/cylinder/_sources/quickstart.md.txt>
-   Matching rules, placeholders, `.tree.` handlers:
    <https://plasmacan.github.io/cylinder/_sources/routing.md.txt>
-   Serving files, caching, compressed files, what is never sent:
    <https://plasmacan.github.io/cylinder/_sources/static-files.md.txt>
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
-   Reloading, logging, streaming, thread safety:
    <https://plasmacan.github.io/cylinder/_sources/operations.md.txt>
-   Deployment, reverse proxies, worker threads and processes, running under ASGI:
    <https://plasmacan.github.io/cylinder/_sources/deployment.md.txt>
-   Every filename, parameter, and option in tables:
    <https://plasmacan.github.io/cylinder/_sources/reference.md.txt>
-   A pre-deployment checklist: <https://plasmacan.github.io/cylinder/_sources/security.md.txt>
-   Why Cylinder itself is written the way it is, for work on the framework and not on an app:
    <https://plasmacan.github.io/cylinder/_sources/design.md.txt>
-   What changed between versions: <https://plasmacan.github.io/cylinder/_sources/changelog.md.txt>
-   What changed before 0.5.0: <https://plasmacan.github.io/cylinder/_sources/changelog-older.md.txt>

Links inside those pages such as `routing.md#placeholders` refer to the other pages in this list.

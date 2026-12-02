# Hooks

A hook is a file that runs before or after the page handlers in its part of the tree. Hooks are how you
apply one piece of logic to a whole section of a site: an authentication check for everything under
`/admin`, a set of security headers for every page, a JSON content type for an API.

Because a hook is a file in the tree, you can see where it applies. There is no middleware stack to trace
and no ordering to configure.

## Early hooks and late hooks

There are two kinds, marked in the filename:

-   **Early hooks** (`.early`) run before the page handler.
-   **Late hooks** (`.late`) run after it.

```text
my_webapps
    |-- webapp1.page.get.py
    |-- /webapp1
        |-- /API
            |-- v2.late.get.py
            |-- /v2
                |-- reports.early.get.py
                |-- reports.page.get.py
                |-- users.page.get.py
                |-- /reports
                    |-- company.page.get.py
```

In this layout:

-   `v2.late.get.py` is a late hook for `GET` requests under `/API/v2`
-   `reports.early.get.py` is an early hook for `GET` requests under `/API/v2/reports`

A hook is named and placed like a page handler: `reports.early.get.py` sits beside the `reports` directory
and covers `/API/v2/reports` and everything beneath it.

A `GET` request to `/API/v2/reports/company` runs:

1.  `reports.early.get.py`
2.  `company.page.get.py`
3.  `v2.late.get.py`

A `GET` request to `/API/v2/users` runs:

1.  `users.page.get.py`
2.  `v2.late.get.py`

A hook is a `main()` function like any other handler. It can ask for the same
[parameters](handlers.md#handler-parameters) and it returns the response.

Hooks also run around [static files](static-files.md), so a late hook can add headers to them.

## What each kind is for

Early hooks are a good place to check something before the page runs, or to set a default the page may
override. A late hook runs after the page handler and gets the last word, so it is the place to enforce
something.

For example, if `v2.late.get.py` contains:

```python
def main(response):
    response.headers["Content-Security-Policy"] = "default-src 'self';"
    return response
```

then every `GET` response under `/API/v2` carries that policy, even if a page handler set a different one.

## Example: protecting a section of a site

To require a token for everything under `/admin`, add one early hook:

```text
my_webapps
    |-- webapp1.page.get.py
    |-- /webapp1
        |-- admin.early.default.py
        |-- admin.page.get.py
        |-- /admin
            |-- users.page.get.py
            |-- users.page.post.py
```

`admin.early.default.py`:

```python
import hmac

def main(request, response, abort, config):
    supplied = request.headers.get("X-Admin-Token", "")
    if not hmac.compare_digest(supplied, config["admin_token"]):
        abort(401)
    return response
```

Calling [`abort()`](errors.md#abort) in an early hook stops the request before the page handler runs. The
hook is named `.default` so that it covers every HTTP method, and `config` is an
[extra parameter](composition.md#extra-parameters-on-main) supplied by the application.

None of the handlers under `/admin` mention authentication. A page added to that directory next year is
protected without anyone remembering to protect it.

## Every hook on the path runs

A request runs every hook between the site root and its URL, not only the closest one:

-   **Early hooks run from the site root down.** The hook at the root runs first, and the one closest to
    the URL runs last, just before the page handler.
-   **Late hooks run from the URL back up.** The hook closest to the URL runs first, and the hook at the
    root runs last.

Given these hooks:

```text
my_webapps
    |-- webapp1.early.default.py
    |-- webapp1.late.default.py
    |-- /webapp1
        |-- admin.early.default.py
        |-- admin.late.default.py
        |-- /admin
            |-- reports.early.default.py
            |-- reports.page.get.py
```

a `GET` request to `/admin/reports` runs:

1.  `webapp1.early.default.py`
2.  `admin.early.default.py`
3.  `reports.early.default.py`
4.  `reports.page.get.py`
5.  `admin.late.default.py`
6.  `webapp1.late.default.py`

The order is what makes hooks safe to rely on:

-   **A hook can only add to the ones above it.** If authentication for the whole site lives in the early
    hook at the root, a hook added later for `/admin` runs after it, and cannot switch it off. When an
    early hook calls `abort()`, the early hooks below it and the page handler do not run.
-   **The root has the last word on the response.** A header set in the late hook at the root is set after
    every other hook and handler has run, so nothing deeper in the tree can change it.

A hook for a section therefore holds only what is particular to that section:

```python
# admin/reports.early.default.py
def main(response, abort, g):
    # the hooks above this one have already checked that the visitor is signed in
    if "reports" not in g.permissions:
        abort(403)
    return response
```

To see which hooks apply to a URL, list the directories above it. Every file there with `.early.` or
`.late.` in its name, for the request's method, runs.

A hook cannot opt out of the ones above it. When one part of a protected section has to be public, such as
`/admin/login`, make the exception in the hook that does the protecting, where it can be seen:

```python
# admin.early.default.py
def main(request, response, abort):
    if request.path != "/admin/login" and not request.cookies.get("session_id"):
        abort(302, "/admin/login")
    return response
```

## Hooks and HTTP methods

Hooks are matched by method in the same way as page handlers:

-   `reports.early.get.py` runs for `GET` and `HEAD` requests only.
-   `reports.early.post.py` runs for `POST` requests only.
-   `reports.early.default.py` runs for any method that has no hook of its own at that path.

The method only chooses between the hooks at one path. With both `reports.early.get.py` and
`reports.early.default.py`, a `GET` runs the `.get` file and not the `.default` one. The hooks at the paths
above are chosen separately, each by the same rule.

For a hook that must apply to everything, such as authentication or CORS, use `.default`. A hook named
`.get` does not run for a `POST`, wherever it is in the tree.

## Example: a header on every response

To allow cross-origin requests across an entire site, put an early hook at the root:

```text
my_webapps
    |-- webapp1.early.default.py
    |-- webapp1.page.get.py
    |-- /webapp1
        |-- /API
            |-- /v2
                |-- reports.page.get.py
```

`webapp1.early.default.py`:

```python
def main(response):
    response.access_control_allow_origin = "*"
    return response
```

Because the hook is at the root, it runs for every request to the site, whatever other hooks a section
adds.

## Example: redirecting a stray slash

Cylinder serves a page at [one URL only](routing.md#one-spelling-for-each-url), so `/about/` is a `404`
when the page is `/about`. A site that would sooner send that visitor on to the page can do it in an early
hook at the root, because hooks run before a request is turned down:

`webapp1.early.default.py`:

```python
def main(request, response, abort):
    tidy = "/" + "/".join(part for part in request.path.split("/") if part)
    if request.path != tidy:
        query = request.query_string.decode()
        abort(308, f"{tidy}?{query}" if query else tidy)
    return response
```

The hook takes out a slash at the end and a slash too many, and keeps the query string. A `308` redirect
keeps the method and the body of the request as well. A URL that the hook leaves as it is, such as one with
a `..` in it, is still a `404`.

## What hooks can and cannot do

-   **Early hooks cannot read the request body** unless they opt in. See
    [the rules Cylinder enforces](handlers.md#request-bodies-cannot-be-read-in-early-hooks).
-   **Hooks run whether or not a page is found.** A request for a URL that
    [no page handler serves](routing.md#when-nothing-matches) passes through the early hooks before it is
    answered with a `404` or `405`, and through the late hooks afterwards. So a hook that checks
    authentication turns an anonymous visitor away without revealing which URLs exist, and a header set in
    a hook is on that `404` too.
-   **A hook always covers the paths beneath it.** A page handler takes on the paths beneath it only as a
    [`.tree.` file](routing.md#handlers-for-a-whole-tree). Hooks and error handlers have no such kind,
    because they always cover theirs.
-   **A hook can be named with a placeholder.** `users/{user_id}.early.default.py` runs for `/users/123`
    and everything beneath it, and can ask for `user_id`. See [Placeholders](routing.md#placeholders).
-   **Late hooks run after errors and redirects too.** If a page handler calls `abort()` or raises an
    exception, the late hook still runs on the error response, so a security header set there is never
    skipped. In a late hook, the `e` parameter is the exception, or `None` if the request succeeded. A
    header that only suits a successful response, such as a long `Cache-Control`, needs a check on
    `response.status_code` first. For static files, see
    [what a late hook sees](static-files.md#what-a-late-hook-sees-for-a-static-file).
-   **A late hook that fails does not run twice.** If a late hook raises, the error takes the place of the
    response, and that hook is not run again. The late hooks above it still run, on the error.
-   **Hooks share the response with the page handler.** Whatever an early hook sets on `response` is still
    there when the page handler runs. To pass other data from a hook to a handler, see
    [the `g` object](composition.md#the-g-object).

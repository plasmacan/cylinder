# Hooks

A hook is a file that runs before or after the page handlers in its part of the tree. Hooks are how you
apply one piece of logic to a whole section of a site: an authentication check for everything under
`/admin`, a set of security headers for every page, a JSON content type for an API.

Because a hook is a file in the tree, you can see where it applies. There is no middleware stack to trace
and no ordering to configure.

## Early hooks and late hooks

There are two kinds, marked in the filename:

-   **Early hooks** (`.eh`) run before the page handler.
-   **Late hooks** (`.lh`) run after it.

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- /API
            |-- v2.lh.get.py
            |-- /v2
                |-- reports.eh.get.py
                |-- reports.ex.get.py
                |-- users.ex.get.py
                |-- /reports
                    |-- company.ex.get.py
```

In this layout:

-   `v2.lh.get.py` is a late hook for `GET` requests under `/API/v2`
-   `reports.eh.get.py` is an early hook for `GET` requests under `/API/v2/reports`

A hook is named and placed like a page handler: `reports.eh.get.py` sits beside the `reports` directory and
covers `/API/v2/reports` and everything beneath it.

A `GET` request to `/API/v2/reports/company` runs:

1.  `reports.eh.get.py`
2.  `company.ex.get.py`
3.  `v2.lh.get.py`

A `GET` request to `/API/v2/users` runs:

1.  `users.ex.get.py`
2.  `v2.lh.get.py`

A hook is a `main()` function like any other handler. It can ask for the same
[parameters](handlers.md#handler-parameters) and it returns the response.

Hooks also run around [static files](routing.md#static-files), so a late hook can add headers to them.

## What each kind is for

Early hooks are a good place to check something before the page runs, or to set a default the page may
override. A late hook runs after the page handler and gets the last word, so it is the place to enforce
something.

For example, if `v2.lh.get.py` contains:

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
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- admin.eh.default.py
        |-- admin.ex.get.py
        |-- /admin
            |-- users.ex.get.py
            |-- users.ex.post.py
```

`admin.eh.default.py`:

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

## Only one hook of each kind runs

For each request Cylinder runs at most one early hook and one late hook: the most specific match for each.
Hooks do not chain. A hook deeper in the tree replaces a hook higher up; it does not run in addition to it.

In the first layout above, adding `company.eh.get.py` inside `/reports` would mean that `GET` requests
under `/API/v2/reports/company` run that hook and no longer run `reports.eh.get.py`.

This matters most for hooks that enforce something, such as an authentication check or security headers at
the site root. Adding a more specific hook for part of the site switches the root hook off for that part,
so the new hook has to repeat whatever must still apply. Keep that shared logic in a normal Python module
that both hooks import:

```python
# admin/reports.eh.default.py
from my_checks import require_admin

def main(request, response, abort, config):
    require_admin(request, abort, config)
    # checks that apply only to reports go here
    return response
```

One hook per request keeps the flow easy to follow: you can always name the single early hook and the
single late hook that apply to a URL.

## Hooks and HTTP methods

Hooks are matched by method in the same way as page handlers:

-   `reports.eh.get.py` runs for `GET` and `HEAD` requests only.
-   `reports.eh.post.py` runs for `POST` requests only.
-   `reports.eh.default.py` runs for any method that has no hook of its own at that path.

As with page handlers, a deeper path wins over a more exact method, so a deeper `.default` hook is chosen
over a shallower `.get` hook.

For a hook that must apply to everything, such as authentication or CORS, use `.default`.

## Example: a header on every response

To allow cross-origin requests across an entire site, put an early hook at the root:

```text
my_webapps
    |-- webapp1.eh.default.py
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- /API
            |-- /v2
                |-- reports.ex.get.py
```

`webapp1.eh.default.py`:

```python
def main(response):
    response.access_control_allow_origin = "*"
    return response
```

Because the hook is at the root and nothing more specific overrides it, the header is applied throughout
the site.

## What hooks can and cannot do

-   **Early hooks cannot read the request body** unless they opt in. See
    [the rules Cylinder enforces](handlers.md#request-bodies-cannot-be-read-in-early-hooks).
-   **Late hooks run after errors and redirects too.** If a page handler calls `abort()` or raises an
    exception, the late hook still runs on the error response, so a security header set there is never
    skipped. In a late hook, the `e` parameter is the exception, or `None` if the request succeeded. A
    header that only suits a successful response, such as a long `Cache-Control`, needs a check on
    `response.status_code` first. For static files, see
    [what a late hook sees](routing.md#what-a-late-hook-sees-for-a-static-file).
-   **A late hook that fails does not run twice.** If the late hook itself raises, the error response is
    sent without running it again.
-   **Hooks share the response with the page handler.** Whatever an early hook sets on `response` is still
    there when the page handler runs. To pass other data from a hook to a handler, see
    [the `g` object](composition.md#the-g-object).

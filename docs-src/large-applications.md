# Large applications

Cylinder is a small framework, which says nothing about the size of what you can build with it.
[Why Cylinder](index.md#why-cylinder) says why a site made of files stays easy to work on as it grows. This
page shows how to lay out a large one.

## A layout for a large project

In a large application, most of the code is not in handlers. It is in ordinary Python packages that the
handlers call:

```text
my_project
    |-- cylinder_main.py                  creates the app and its shared objects
    |-- /shop                             a normal package: the application's own logic
        |-- __init__.py
        |-- checks.py                     authentication and permission checks
        |-- orders.py                     queries and business rules
        |-- models.py
    |-- /templates
    |-- /tests
    |-- /my_webapps
        |-- store.404.py
        |-- store.500.py
        |-- store.page.get.py
        |-- store.hook.late.py         headers for the whole site
        |-- /store
            |-- account.hook.early.py  everything under /account requires a login
            |-- /account
                |-- orders.page.get.py
                |-- /orders
                    |-- {order_id}.page.get.py
                |-- settings.page.get.py
                |-- settings.page.post.py
            |-- admin.hook.early.py
            |-- /admin
                |-- ...
            |-- API.404.py
            |-- API.hook.late.py
            |-- /API
                |-- ...
```

The `shop` package sits beside `cylinder_main.py`, so handlers can import it by name.

### Keep handlers thin

A handler's job is to read the request, call the application's logic, and build the response:

```python
# store/account/orders/{order_id}.page.get.py
from shop import orders

def main(order_id, response, abort, db, render_template, g):
    order = orders.find(db, g.user, order_id)
    if order is None:
        abort(404)
    response.content_type = "text/html; charset=utf-8"
    return render_template("order.html", order=order)
```

The name in braces is a [placeholder](routing.md#placeholders): the file answers for any one order, and
`order_id` is the segment of the URL it stood for.

The rules about what an order is and who may see it live in `shop/orders.py`, where they can be unit tested
without a request. The handler stays short enough to read at a glance, however much the rules grow.

### Put shared checks in a module, and call them from hooks

[Every hook between the site root and a URL](hooks.md#every-hook-on-the-path-runs) runs for a request, so a
section's hook adds to the ones above it. In a large site, several sections will have their own hooks. Keep
the logic in a module and let each hook be a few lines that call it:

```python
# shop/checks.py
def require_login(request, abort, g):
    g.user = user_for(request)
    if g.user is None:
        abort(302, "/login")
```

```python
# store/account.hook.early.py
from shop import checks

def main(request, response, abort, g):
    checks.require_login(request, abort, g)
    return response
```

A hook file then reads as a statement of policy for its directory, and the directory listing shows which
sections have one.

### Treat `app_map()` as the application's list of dependencies

Everything a handler can ask for, beyond what Cylinder provides, comes from the dictionary that `app_map()`
returns. Keep that dictionary small and stable: a database session factory, a template renderer,
configuration, a per-request namespace. It is the one place that defines what the whole application can
reach, which makes it easy to review and easy to replace in tests.

### Give each section its own error handling

Error handlers are scoped by path, so the public site, the admin area, and the API can each present errors
their own way without knowing about each other. See
[Different error pages for different sections](errors.md#different-error-pages-for-different-sections).

### Split into several webapps when the parts are separate

One process can serve several webapps, chosen per request in `app_map()`. A public site and an internal
tool that share a database can live in separate directories and still share the `shop` package. See
[Several sites from one process](routing.md#several-sites-from-one-process).

## Working in a large codebase

A few habits make a big tree easy to move around in, and to share.

-   **To find the code for a URL, build the path.** In the `store` webapp, `/account/orders/1234` is
    handled by `store/account/orders/1234.page.get.py`. Nobody names a file for one order, so look in that
    directory for the name in braces instead: `{order_id}.page.get.py`. If neither is there, the nearest
    `.tree.` file up the tree answers, and if there is none the URL is a `404`.
-   **To see what else runs for a URL, list the directories above it.** Files with `.hook.` in their names
    are hooks, and files named for a status code are error handlers. Every hook that is named for a part of
    the URL applies, and the closest error handler.
-   **To see what a handler depends on, read its signature and its imports.** The signature names what it
    is passed, `app_map()` says where each extra comes from, and a namespace such as `g` carries what the
    hooks above it set.
-   **To find every page that uses something, search for the parameter name.** Handlers ask for
    dependencies by name, so `db` or `render_template` is a reliable search term.
-   **Or ask.** `cylinder explain GET /account/orders/1234` prints the hooks, the page, and the error
    handlers of that request in the order they run, without running any of them. See
    [The cylinder command](cli.md).
-   **A team works side by side.** Each page is a file of its own, so branches that add pages merge without
    conflicts. To give a section its own reviewers, give `/my_webapps/store/account/` and
    `/my_webapps/store/account.*` the same owners in `CODEOWNERS`: a section's hooks sit beside its
    directory.

## Testing at scale

-   **Unit test the package.** With handlers kept thin, most logic is in ordinary functions that need no
    request.
-   **Test each section through the [test client](testing.md).** It exercises the real routing, hooks, and
    error handlers, so a test can assert that every page under `/account` redirects without a login.
-   **Test the hooks you rely on.** A hook applies by its name and its place, so a test that a section
    still rejects an anonymous request guards against a hook that was renamed or moved off the path.
-   **Run [`cylinder check`](cli.md#what-is-wrong-in-an-app) in CI.** It reads every handler file, the ones
    that no test requests included, and fails the build for a mistake that would be a `500`.

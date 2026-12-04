# Limits

What Cylinder does not do, on one page. Each line says what to use in its place, or where to read more.

## What Cylinder leaves to other software

-   **Async handlers and WebSockets.** Cylinder is a WSGI framework. A handler is synchronous, and Cylinder
    does not handle WebSockets itself. It can
    [run under an ASGI server](deployment.md#running-under-an-asgi-server), mounted beside async code that
    does. If you want async handlers throughout, a different framework will serve you better.
-   **Templates, databases, and sessions.** Cylinder includes none of them, and it brings no ORM, forms, or
    admin interface. You choose those libraries and pass them in.
    [Composing an application](composition.md) shows how with Jinja2, SQLAlchemy, and a session.
-   **Input validation.**
    [Nothing in a request is checked](security.md#nothing-in-a-request-is-checked-for-you) or converted. A
    handler checks what it uses, by itself or with a validation library.
-   **An OpenAPI document.** Cylinder does not write one from your code. A document that you write is a
    file like any other, and a [file server](static-files.md) sends it.
-   **Protection against cross-site request forgery.** A site that uses cookies for authentication and
    accepts form posts [needs its own](security.md#sessions-and-cookies).
-   **TLS, and a limit on the size of a request.** Both belong to the
    [proxy or the WSGI server](security.md#behind-a-proxy). Cylinder does keep a hook from
    [reading the body](security.md#request-size) of a request that it has not let in.

## What follows from the routing

-   **A hook cannot opt out of the hooks above it.** Every hook on the path runs. An exception for part of
    a section [goes in the hook that covers the section](hooks.md#every-hook-on-the-path-runs).
-   **A `.tree.` handler answers for every path beneath it.** It should
    [turn down the ones it does not serve](routing.md#paths-a-handler-does-not-serve).
-   **A placeholder's value is not converted or checked.** It is a string: the segment of the path, as the
    server decoded it. A handler that wants a number
    [checks for one](security.md#a-placeholders-value-comes-from-the-client).
-   **A directory holds one placeholder.** `{order_id}` and `{invoice_id}` cannot share a directory,
    because nothing in a URL says which of them a value is for.
-   **A URL is served in one spelling.** `/foo/bar/` is not `/foo/bar`, and gets a `404`. See
    [One spelling for each URL](routing.md#one-spelling-for-each-url), and
    [the hook that redirects a stray slash](hooks.md#example-redirecting-a-stray-slash).
-   **No URL is built for you.** Cylinder has no function that makes the URL of a page. The URL is the path
    of the file, so a link is written out.

## What follows from running a handler file for each request

-   **Handler files run on every request.** They are checked on disk and run again each time. Keep work out
    of the top of a handler file, as [Handlers](handlers.md#what-belongs-at-the-top-of-a-handler-file)
    explains.
-   **A class that is defined in a handler file is a new class for each request.** `pickle` cannot store an
    object of one, and an object that outlives its request is not an instance of the class that the next
    request builds. The [same section](handlers.md#what-belongs-at-the-top-of-a-handler-file) says where
    such a class goes.
-   **A handler file cannot be imported.** Its name has dots in it. Code that two handlers share goes in an
    ordinary module, and a test that calls a handler
    [loads it by its path](testing.md#testing-a-handler-directly).
-   **A module that a handler imports is loaded once.** An edit to a handler file takes effect on the next
    request, and an edit to a module that it imports
    [needs a restart](operations.md#reloading-and-restarts).
-   **A handler cannot make a request to an app.** What Cylinder knows of a request is kept for the context
    that it runs in, so a request made from inside it, as through an app's test client, would take its
    place. An app refuses while a request runs in its context, and the handler fails with a `500`. Code
    that two pages share goes in an ordinary module, which each of their handlers calls.

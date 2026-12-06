# Limits

Cylinder routes requests, and leaves the rest to software that does it well. This page lists what it leaves
out, and what follows from its design, each with what to use or where to read more.

## What Cylinder leaves to other software

-   **WebSockets.** A page that the server tells of what happens, such as a chat or a dashboard, needs
    none: [server-sent events](operations.md#server-sent-events) come from a page handler like any other,
    and the page sends with ordinary requests. Where a page and the server talk both ways without pause, or
    send binary data, Cylinder can be [mounted in an async framework](async.md#next-to-async-code) that
    handles WebSockets beside it, under an ASGI server.
-   **Templates, databases, and sessions.** Cylinder includes none of them, and it brings no ORM, forms, or
    admin interface. You choose those libraries and pass them in.
    [Composing an application](composition.md) shows how with Jinja2, SQLAlchemy, and a session.
-   **Input validation.** [Nothing in a request is checked](security.md#what-a-client-sends) or converted.
    A handler checks what it uses, by itself or with a validation library.
-   **An OpenAPI document.** Cylinder does not write one from your code. A document that you write is a
    file like any other, and a [file server](static-files.md) sends it.
    [`cylinder check --openapi`](cli.md#an-openapi-document) holds the webapp against it.
-   **A CSRF token.** An API that takes JSON [needs none](json-apis.md#requests-from-other-sites), and a
    site that takes plain form posts [checks its own](security.md#sessions-and-cookies).
-   **TLS, and a limit on the size of a request.** Both belong to the
    [proxy or the server](security.md#behind-a-proxy). Cylinder does keep a hook from
    [reading the body](security.md#request-size) of a request that it has not let in.

## What follows from the routing

-   **A hook cannot opt out of the hooks above it.** Every hook on the path runs. An exception for part of
    a section [goes in the hook that covers the section](hooks.md#every-hook-on-the-path-runs).
-   **A URL is served in one spelling.** `/foo/bar` is the page, and `/foo/bar/` is not. See
    [One spelling for each URL](routing.md#one-spelling-for-each-url), and
    [the hook that redirects a stray slash](hooks.md#example-redirecting-a-stray-slash).
-   **No URL is built for you.** Cylinder has no function that makes the URL of a page. The URL is the path
    of the file, so a link is written out.

## What follows from running a handler file for each request

-   **Handler files run on every request.** That is what lets an edit take effect at once. What lives
    longer than a request goes in a module, as
    [Handlers](handlers.md#what-belongs-at-the-top-of-a-handler-file) explains.
-   **A handler file cannot be imported.** Its name has dots in it. Code that two handlers share goes in an
    ordinary module, and a test that calls a handler
    [loads it by its path](testing.md#testing-a-handler-directly).
-   **A module that a handler imports is loaded once.** An edit to a handler file takes effect on the next
    request, and an edit to a module that it imports
    [needs a restart](operations.md#reloading-and-restarts).

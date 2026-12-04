# Security

A checklist to go through before an app faces the internet. Each line links to the page that explains it.

## Files

-   Files for the browser are in a directory of their own, such as `assets`, served by a handler beside it.
    No handler serves the whole site. See [Serving files](static-files.md#serving-files).
-   Modules, databases, templates, configuration, keys, exports, and uploads are beside the webapp
    directory, and not in it. See [What is never served](static-files.md#what-is-never-served).
-   Each `.tree.` handler turns down the paths beneath it that it does not serve. See
    [Paths a handler does not serve](routing.md#paths-a-handler-does-not-serve).

## What a client sends

-   Each handler checks every value that it uses: a query parameter, a form field, a header, a cookie, a
    JSON body, and the value of a placeholder. Cylinder converts and checks none of them. See
    [Creating](json-apis.md#creating) and [Placeholders](routing.md#placeholders).
-   A value in a URL is not a permission: `/users/123/settings` says which user is asked about, and not who
    is asking. See [Nested resources](json-apis.md#nested-resources).
-   `app_map()` looks the webapp up in a table you wrote, and never builds it from the request. See
    [Several sites from one process](routing.md#several-sites-from-one-process).
-   A redirect goes to a destination from the request only if it is one you expect. See
    [Redirecting to a URL from the request](errors.md#redirecting-to-a-url-from-the-request).

## Hooks and headers

-   Each protected section has its check in an early hook, and every line there that lets a method or a
    path through is meant as an exception. See [Hooks and HTTP methods](hooks.md#hooks-and-http-methods).
-   Each hook is a file, and not a symbolic link, which does not run. See
    [What is never served](static-files.md#what-is-never-served).
-   A test checks that each protected section turns away an anonymous request, for each method it accepts.
    See [Testing at scale](large-applications.md#testing-at-scale).
-   A header that must be on every response is set in a late hook at the root, and one that must be on a
    plain `500` too, in the proxy. See [Every hook on the path runs](hooks.md#every-hook-on-the-path-runs)
    and [Cylinder always answers](errors.md#cylinder-always-answers).
-   A header that suits success only, such as `Cache-Control: public`, is set after the last place that can
    abort, or in a late hook that checks the status. See
    [What survives an abort](errors.md#what-survives-an-abort).
-   A `500` handler sends a generic message, and never a traceback. See
    [Uncaught exceptions](errors.md#uncaught-exceptions).

## Sessions and cookies

-   The session cookie is set with `httponly=True`, with `secure=True` in production, and perhaps with
    `samesite="Lax"`, and the server accepts only session IDs that it issued. See
    [Sessions](composition.md#sessions).
-   A site that signs in with a cookie and accepts form posts checks a CSRF token in an early hook. See
    [When a hook needs the body](handlers.md#when-a-hook-or-an-error-handler-needs-the-body).

## Behind a proxy

-   The app believes only the forwarding headers that your own proxies set. See
    [Behind a reverse proxy](deployment.md#behind-a-reverse-proxy).
-   `request_id_header` names a header only if the proxy replaces what a client sends in it. See
    [Request IDs](operations.md#request-ids).
-   The server drops a request header with an underscore in its name, as Waitress, Gunicorn, Werkzeug's
    development server, and Cylinder's ASGI app do. A proxy that replaces `X-Real-Ip` leaves `X_Real_Ip`
    alone, and to a WSGI app the two are one name.
-   HTTPS ends at the proxy or the server. Cylinder does not handle TLS.
-   A rule in the proxy that names a path, such as `/admin`, reads `%2F` as a slash, as the server does
    before Cylinder sees the path, or the check is in a hook instead. See
    [One spelling for each URL](routing.md#one-spelling-for-each-url).

## Request size

-   The proxy or the server limits the size of a request body. Cylinder sets no limit, but for the body
    that an async page is given in memory under an ASGI server: 16 MiB. See
    [Reading the body](async.md#reading-the-body).
-   Under Uvicorn, a proxy that buffers request bodies is in front, and `--limit-concurrency` is set. See
    [Threads](async.md#threads).
-   The body is read in page handlers, and every `request.shallow = False` in a hook or an error handler is
    meant as an exception. See
    [Only a page handler reads the request body](handlers.md#only-a-page-handler-reads-the-request-body).

## Reporting a vulnerability

Please report security problems privately through the
[repository's security page](https://github.com/plasmacan/cylinder/security), not in a public issue.

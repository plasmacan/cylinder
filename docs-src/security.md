# Security

Cylinder keeps its own surface small: it is one file, it depends only on Werkzeug, and it keeps no state
between requests. The security of an app built on it mostly comes down to a handful of facts about how
requests are routed. This page collects them into a checklist to go through before an app faces the
internet.

## Your code and your static files share a tree

Any file in a webapp's directory that is not a handler is served to anyone who asks for it.

Cylinder holds back the files most likely to leak source or secrets: any path with a segment that starts
with a dot, and any filename that contains `.py`. The details are under
[What is never served](routing.md#what-is-never-served).

Everything else is public. Before deploying, check that the webapp directory contains none of these:

-   databases, such as a `.sqlite` file
-   templates, if they contain logic or comments you would not publish
-   configuration, credentials, or key files
-   data exports, backups, or uploads from users

Keep them beside the webapp directory, not inside it. The layouts in
[Composing an application](composition.md) all do this.

## A handler answers for every path beneath it

A handler is the closest match for any path under its own that has no file. Unless it checks, it returns
`200` for URLs that do not exist.

That is mostly a correctness problem, with a security edge: scanners see a site where every URL "works",
caches store junk URLs, and an old path you thought was gone may still answer. Have handlers that take no
dynamic segments reject them:

```python
def main(response, remainder, abort):
    if remainder:
        abort(404)
    ...
```

See [Returning 404 for paths you do not serve](routing.md#returning-404-for-paths-you-do-not-serve).

## A deeper hook replaces a shallower one

Only one early hook and one late hook run for a request. If authentication for the whole site lives in a
hook at the root, and someone adds a hook for one section, the root hook no longer runs for that section.

-   Keep each check in a normal module, and call it from every hook that needs it.
-   Name enforcing hooks `.default`. A hook named `.get` does not run for `POST`.
-   After adding a hook, confirm with a test that the section it covers still rejects an unauthenticated
    request.

See [Only one hook of each kind runs](hooks.md#only-one-hook-of-each-kind-runs).

## Put headers that must be on every response in a hook at the root

Headers and cookies set before a request is aborted are
[kept on the error response](errors.md#what-survives-an-abort), so a security header set in a hook is sent
with error pages and redirects as well as with successful pages.

Two things can still leave a header off a response:

-   **A more specific hook.** It replaces the root hook for its section, as described above.
-   **A request that no page handler matches.** It gets a `501` before the early hook runs. A late hook
    still runs on it.

A late hook at the root, named `.default`, covers both. It runs last on every response, including the ones
an early hook never saw, and it gets the final say over anything a handler set.

The reverse also applies: a header set before an abort stays on the error response. Do not set
`Cache-Control: public` or a similar success-only header before the last point where a handler might abort,
or an error page could be cached. A late hook runs on error pages and redirects as well, so one that sets
such a header should check `response.status_code` first.

## Choose the webapp from a fixed table

`app_map()` decides which directory serves a request. If it serves different sites for different hostnames,
look the hostname up in a dictionary you wrote:

```python
SITES = {"foo.com": "foo", "bar.com": "bar"}

def app_map(request):
    return "my_webapps", SITES.get(request.host, "bar")
```

Never build the webapp name or directory from a value in the request, such as the `Host` header or a query
parameter. Those are chosen by the client, and a crafted value could point Cylinder at a directory you did
not mean to serve.

## Do not show tracebacks to visitors

Without a `500` error handler, Cylinder logs the traceback and sends Werkzeug's plain `500` page, which
reveals nothing. If you write a `500` handler, log the traceback there and send a generic message. See
[Uncaught exceptions](errors.md#uncaught-exceptions).

## Sessions and cookies

Cylinder leaves sessions to you. If you use the [example implementation](composition.md#sessions) or write
your own:

-   Set `httponly=True` and, in production, `secure=True` on the session cookie. Consider `samesite="Lax"`.
-   Never accept a session ID that the server did not issue. The example does this.
-   Store session data on the server, or sign it. Do not trust data that round-trips through the browser.
-   Cylinder has no built-in protection against cross-site request forgery. A site that uses cookies for
    authentication and accepts form posts needs its own.

## Behind a proxy

If the app runs behind a reverse proxy, configure [`ProxyFix`](operations.md#behind-a-reverse-proxy) with
the exact number of proxies you operate. Trusting forwarding headers that your own proxies do not set lets
a client forge its address.

Terminate HTTPS at the proxy or the WSGI server. Cylinder does not handle TLS.

## Request size

Cylinder does not limit the size of a request body. Set a limit in your proxy or WSGI server.

## Reporting a vulnerability

Please report security problems privately through the
[repository's security page](https://github.com/plasmacan/cylinder/security), not in a public issue.

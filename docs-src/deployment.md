# Deployment

This page covers putting a Cylinder app into production: finding the webapps, WSGI servers, reverse
proxies, and serving more requests at once. [Operations](operations.md) covers reloading, logging,
streaming, and sharing state between requests.

`get_app()` returns a standard WSGI application, so anything that can host one can host it. To run under an
ASGI server instead, see [Async and ASGI](async.md).

## Find the webapps without relying on the working directory

A relative `site_dir` is resolved against the directory the process was started from. Started from another,
it leads nowhere, and every request is a `500` whose log line names the path that is not a directory. In
production, where a service manager chooses that directory, return an absolute path:

```python
import pathlib

WEBAPPS = pathlib.Path(__file__).parent / "my_webapps"

def app_map(request):
    return WEBAPPS, "webapp1"
```

## Expose the app for a WSGI server

Servers such as Gunicorn and uWSGI import a module and look for the application object, so create it at
module level:

```python
# cylinder_main.py
import logging
import pathlib

import cylinder

WEBAPPS = pathlib.Path(__file__).parent / "my_webapps"

def app_map(request):
    return WEBAPPS, "webapp1"

app = cylinder.get_app(app_map, log_level=logging.INFO, request_id_header="X-Request-ID")
```

and point the server at it, for example `gunicorn cylinder_main:app`. Name a `request_id_header` only where
[a proxy sets that header](operations.md#request-ids) on every request, and leave the option out with no
proxy.

## Behind a reverse proxy

Behind nginx, a load balancer, or a CDN, the address and scheme the app sees are the proxy's. The proxy
sends the original ones in headers such as `X-Forwarded-For`. Once the app is told to believe them,
`request.remote_addr`, `request.scheme`, and `request.host` reflect the original request.

Under Waitress, name the proxy and the headers it sets:

```python
waitress.serve(
    app,
    host="127.0.0.1",
    port=8080,
    trusted_proxy="127.0.0.1",
    trusted_proxy_headers="x-forwarded-for x-forwarded-proto x-forwarded-host",
)
```

`trusted_proxy` is the address the proxy connects from. Waitress believes the headers only on connections
from that address. From any other, and from every connection when no proxy is named, it removes them before
the app sees them, which is why `ProxyFix` has no effect under Waitress.

Under another server, wrap the app in Werkzeug's
[`ProxyFix`](https://werkzeug.palletsprojects.com/en/stable/middleware/proxy_fix/):

```python
from werkzeug.middleware.proxy_fix import ProxyFix

app = ProxyFix(cylinder.get_app(app_map), x_for=1, x_proto=1, x_host=1)
```

Set each number to the count of proxies you actually run that set that header. Trusting a header that no
proxy of yours sets lets a client forge it.

## Many slow requests at once

A request holds a worker thread until its response is complete, including the time its handler spends
waiting on a database or on another service. When every thread is busy, new requests wait for one.

Waitress starts with 4 threads. If your handlers spend their time waiting, give it more:

```python
waitress.serve(app, host="127.0.0.1", port=8080, threads=100, connection_limit=200)
```

-   `threads` is how many requests can be in progress at once. A waiting thread costs little, so a few
    hundred is reasonable.
-   `connection_limit` is how many connections Waitress holds open. It defaults to 100, and it counts the
    idle connections that browsers keep open as well as requests in progress, so set it higher than
    `threads`. Connections past the limit wait in the operating system's queue until Waitress accepts them.

**On Windows, keep `connection_limit` at 500 or below.** Waitress watches its connections with `select()`,
which takes at most 512 sockets on Windows. With a higher limit, Waitress stops with
`ValueError: too many file descriptors in select()` when more connections than that are idle at once. So
one Waitress process on Windows serves about 500 requests at a time. On other systems the limit is 1024,
and passing
[`asyncore_use_poll=True`](https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html)
removes it.

Gunicorn starts with one worker that handles one request at a time.
`gunicorn --threads 100 cylinder_main:app` gives it 100 threads.

## A process for each core

More threads help handlers that wait. They do not help handlers that compute: in the standard build of
Python, only one thread in a process runs Python code at a time, so a process uses one core however many
threads it has. To use every core, run a process for each.

Gunicorn does this itself. Give it a worker for each core, and threads for the requests that wait:

```bash
gunicorn --workers 4 --threads 25 cylinder_main:app
```

On a machine with four cores, that is four processes of 25 threads each, so 100 requests can be in progress
at once.

Gunicorn does not run on Windows. There, start Waitress once for each core, each on its own port, and put a
reverse proxy that balances the load in front of them, trusted as
[Behind a reverse proxy](#behind-a-reverse-proxy) says.

A few things change with more than one process:

-   **Each process has its own memory.** A lock, a cache, or a counter in one is not seen by the others.
    [Thread safety](operations.md#thread-safety) has more on this.
-   **A handler edit still needs no restart.** Every process loads handler files as requests arrive. A
    change to a module needs every process restarted.
-   **A log file is for one process.** Python's logging does not support several processes writing to one
    file, so put the process ID in its name.

## Static files in production

Cylinder serves static files in chunks without reading them into memory. It
[answers conditional and range requests](static-files.md#caching-and-partial-downloads), so browsers
revalidate cheaply and downloads can resume.

By default a browser checks with the server before reusing a cached file. For assets whose URL changes
whenever their content does, set a long `Cache-Control` in the handler that serves them, as
[Changing what is sent](static-files.md#changing-what-is-sent) shows. For a very busy site, serve static
files from your proxy or a CDN.

A range is read from its first byte, wherever in the file that is, so seeking around a file of several
gigabytes costs no more than reading its start.

## Before you go live

[Security](security.md) is a short checklist of things to confirm before an app faces the internet.

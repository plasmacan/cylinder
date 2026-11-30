# Operations

This page covers running a Cylinder app: what needs a restart, logging, streaming, sharing state between
requests, and deployment.

## Reloading and restarts

Cylinder has no development mode. Page handlers, hooks, and error handlers are loaded when a request
arrives, so a change to one of those files takes effect on the next request, in development and in
production alike.

Anything else is ordinary long-lived Python and needs a restart:

| You changed                                                  | Restart needed |
| ------------------------------------------------------------ | -------------- |
| A page handler, hook, or error handler file                  | No             |
| A static file                                                | No             |
| `cylinder_main.py`                                           | Yes            |
| A module imported by `cylinder_main.py` or by a handler file | Yes            |
| An object created once and passed through `app_map()`        | Yes            |

Loading at request time has a consequence for what you put at the top of a handler file, which
[Handlers](handlers.md#what-belongs-at-the-top-of-a-handler-file) explains.

## Logging

Every handler can ask for `logger`, a standard Python logger:

```python
def main(response, logger):
    logger.info("building the report")
    return "done"
```

Cylinder also logs each request itself: a line when it arrives and a line with the status and duration when
it completes.

### Request IDs

Every log record carries a request ID, so all the records for one request can be found together. By default
Cylinder generates the ID. If your proxy or CDN already assigns one, tell Cylinder which header carries it:

```python
app = cylinder.get_app(app_map, request_id_header="X-Request-ID")
```

Cloudflare, for example, uses `Cf-Ray`. If the header is missing from a request, Cylinder generates an ID
for it.

### Where logs go

Two options on `get_app()` control output:

-   `log_level` sets the level. It defaults to `logging.DEBUG`, which is detailed; `logging.INFO` is a
    common choice in production.
-   `log_handler` sets the destination. It defaults to a `StreamHandler` writing to standard error. Pass
    any `logging.Handler`: a file handler, an SMTP handler, or `logging.NullHandler()` to silence logging.

To change the format, replace `cylinder.log_formatter` before calling `get_app()`. This is the default:

```python
import cylinder
import logging

cylinder.log_formatter = logging.Formatter(
    "%(levelname)s %(timestamp)s %(filename)s:%(lineno)s %(request_id)s\n    %(message)s\n",
    "%Y-%m-%d %H:%M:%S%z",
)
```

`request_id` and `timestamp` are fields that Cylinder adds to each record.

### Logging never slows a response

Log records go onto a queue and are written by a background thread, so a response is never held up by a
slow handler such as [`SMTPHandler`](https://docs.python.org/3/library/logging.handlers.html#smtphandler).

The queue holds at most 1000 records. If the handler falls that far behind, Cylinder discards the oldest
waiting records to make room for new ones, without reporting that it did so. To change the limit, set
`cylinder.log_queue_length` before calling `get_app()`:

```python
import cylinder

cylinder.log_queue_length = 10000
```

## Streaming

### Streaming a response

To send a response in pieces, without building the whole body in memory, assign an iterable such as a
generator to `response.response`:

```python
import time

def main(response):
    response.response = countdown()
    return response

def countdown():
    for number in range(10, 0, -1):
        time.sleep(1)
        yield f"{number}\n"
```

Each value the generator yields is sent to the client as it is produced.

Hooks still run in the normal way. They run before the body is sent, so a late hook can set headers on a
streamed response but does not see its content.

If the generator uses a resource that must be released afterwards, register the cleanup with
[`response.call_on_close()`](composition.md#cleaning-up-after-a-request), which runs after the last piece
has been sent.

### Streaming a request

A large upload can be read in pieces through `request.stream`, without loading it into memory:

```python
def main(request, response):
    total_bytes = 0

    while True:
        chunk = request.stream.read(4096)
        if not chunk:
            break
        total_bytes += len(chunk)

    return f"received {total_bytes} bytes"
```

`request.data`, `request.form`, and `request.get_json()` read and buffer the whole body. To stream, use
`request.stream` and none of those.

## Thread safety

Thread safety in Cylinder works the way it does in any WSGI application. Requests may be handled at the
same time, on threads or in separate processes, depending on the server. Waitress uses threads.

Cylinder itself keeps no state between requests. If your application shares something between requests that
is not safe to use concurrently, protect it. Pass a lock in through `app_map()`:

```python
import cylinder
import waitress
import threading

lock = threading.Lock()

def main():
    app = cylinder.get_app(app_map)
    waitress.serve(app, host="127.0.0.1", port=8080)

def app_map(request):
    return "my_webapps", "webapp1", {"lock": lock}

if __name__ == "__main__":
    main()
```

and use it where it is needed:

```python
def main(response, lock):
    with lock:
        # do something that is not thread-safe
        pass
    return response
```

A lock created this way is shared by the threads of one process. A server that runs several worker
processes gives each process its own copy, so state that every worker must see belongs in a database or
cache.

## Deployment

A Cylinder app is a standard WSGI application, so anything that can host one can host it.

### Find the webapps without relying on the working directory

A relative `site_dir` is resolved against the directory the process was started from. In production, where
a service manager chooses that directory, return an absolute path:

```python
import pathlib

WEBAPPS = pathlib.Path(__file__).parent / "my_webapps"

def app_map(request):
    return WEBAPPS, "webapp1"
```

### Expose the app for a WSGI server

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

and point the server at it, for example `gunicorn cylinder_main:app`.

### Behind a reverse proxy

Behind nginx, a load balancer, or a CDN, the address and scheme the app sees are the proxy's. Wrap the app
in Werkzeug's [`ProxyFix`](https://werkzeug.palletsprojects.com/en/stable/middleware/proxy_fix/) so that
`request.remote_addr`, `request.scheme`, and `request.host` reflect the original request:

```python
from werkzeug.middleware.proxy_fix import ProxyFix

app = ProxyFix(cylinder.get_app(app_map), x_for=1, x_proto=1, x_host=1)
```

Set each number to the count of proxies you actually run that set that header. Trusting a header that no
proxy of yours sets lets a client forge it.

### Static files in production

Cylinder serves static files in chunks without reading them into memory. It
[answers conditional and range requests](routing.md#caching-and-partial-downloads), so browsers revalidate
cheaply and downloads can resume.

By default a browser checks with the server before reusing a cached file. For assets whose URL changes
whenever their content does, set a long `Cache-Control` in a late hook, as that section shows. For a very
busy site, serve static files from your proxy or a CDN.

One limit to know: a range that starts deep inside a very large file is served by reading and discarding
the bytes before it, not by seeking. That is fine for ordinary assets and slow for seeking around a
multi-gigabyte file.

### Before you go live

[Security](security.md) is a short checklist of things to confirm before an app faces the internet.

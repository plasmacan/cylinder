# Operations

This page covers running a Cylinder app: what needs a restart, logging, streaming, sharing state between
requests, and deployment.

## Reloading and restarts

Cylinder has no development mode. Page handlers, hooks, and error handlers are loaded when a request
arrives, so a change to one of those files takes effect on the next request, in development and in
production alike. Cylinder sees a change as a different modification time or size, so a tool that replaces
a file and keeps both will not be noticed.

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

### Restarting automatically during development

You do not have to do those restarts by hand. Werkzeug, which is installed with Cylinder, has a development
server that watches the project's Python files and restarts the process when one changes. Use it while you
work, and keep a production server for everything else:

```python
# cylinder_main.py
import sys

import cylinder
import waitress
from werkzeug.serving import run_simple

def main():
    app = cylinder.get_app(app_map)
    if "--dev" in sys.argv:
        run_simple("127.0.0.1", 8080, app, use_reloader=True, exclude_patterns=["*/my_webapps/*"])
    else:
        waitress.serve(app, host="127.0.0.1", port=8080)

def app_map(request):
    return "my_webapps", "webapp1"

if __name__ == "__main__":
    main()
```

Start it with `python cylinder_main.py --dev`. Edit a module that a handler imports, and about a second
later requests are answered by the new code.

A few things to know:

-   **`exclude_patterns` leaves the handler files to Cylinder.** The reloader watches every `.py` file in
    the project, not only imported modules. Without the pattern, saving a handler file restarts the process
    too, which is slower than Cylinder loading it on the next request and discards anything held in memory.
-   **Only Python files are watched.** To restart when another file changes, such as a configuration file
    read at startup, list it in `extra_files`.
-   **`cylinder_main.py` runs twice at startup.** The reloader runs it once to watch and once more, in a
    child process, to serve. Anything it does at startup, including Cylinder's first log line, happens in
    both.
-   **A module that fails to import stops the server.** If an edit leaves a syntax error in a module that
    `cylinder_main.py` imports, the restart fails, the traceback is printed, and the process exits. Fix the
    error and start it again.

The Werkzeug server is for development only. [Deployment](#deployment) covers production.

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

### Running under an ASGI server

Cylinder is a WSGI framework, and it also runs under any ASGI server through an adapter. That lets you use
servers such as Uvicorn or Hypercorn, deploy to hosting that expects ASGI, and run a Cylinder site in the
same process as async code.

Install [a2wsgi](https://pypi.org/project/a2wsgi/) and wrap the app:

```python
# cylinder_main.py
import cylinder
from a2wsgi import WSGIMiddleware

def app_map(request):
    return "my_webapps", "webapp1"

app = cylinder.get_app(app_map)
asgi_app = WSGIMiddleware(app)
```

Then point the ASGI server at the wrapped app, for example `uvicorn cylinder_main:asgi_app`.

The adapter runs each request on a worker thread, so nothing about your handlers changes. These were
checked with a2wsgi 1.10 on Uvicorn 0.55: pages, form and JSON posts, `abort()` and redirects, static files
with conditional and range requests, `HEAD`, responses streamed a piece at a time, and
[cleanup callbacks](composition.md#cleaning-up-after-a-request).

#### Next to async code

The main reason to do this is to put a Cylinder site beside something that needs async, such as a WebSocket
endpoint. Mount the wrapped app inside an async framework. With [Starlette](https://www.starlette.io/):

```python
import cylinder
from a2wsgi import WSGIMiddleware
from starlette.applications import Starlette
from starlette.routing import Mount, WebSocketRoute

def app_map(request):
    return "my_webapps", "webapp1"

async def echo(websocket):
    await websocket.accept()
    async for message in websocket.iter_text():
        await websocket.send_text(f"echo: {message}")

cylinder_app = cylinder.get_app(app_map)

asgi_app = Starlette(
    routes=[
        WebSocketRoute("/ws", echo),
        Mount("/", app=WSGIMiddleware(cylinder_app)),
    ]
)
```

`/ws` is handled by the async endpoint, and every other URL goes to Cylinder.

#### What the adapter does not change

-   **Handlers are still synchronous.** A handler cannot be `async def`. Each request in progress occupies
    a worker thread, so this brings no extra concurrency.
-   **Cylinder itself does not handle WebSockets.** They belong to the async app you mount it in.
-   **A request body sent without a `Content-Length` arrives empty.** Werkzeug only reads a chunked body
    when the server says the input stream ends cleanly, and the adapter does not say so. It does end
    cleanly, so you can say it yourself:

    ```python
    def input_terminated(environ, start_response):
        environ["wsgi.input_terminated"] = True
        return app(environ, start_response)

    asgi_app = WSGIMiddleware(input_terminated)
    ```

    Browsers and most clients send a `Content-Length`, so this only matters for clients that stream an
    upload.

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

# Async and ASGI

Most sites need nothing on this page. A handler that is a plain function, under a WSGI server such as
Waitress or Gunicorn, is the simpler model: a request runs from top to bottom on one thread, and a slow one
holds up that thread and nothing else. The rest of this guide is written that way, and
[Deployment](deployment.md) says how to serve more requests at once with it.

Read on when:

-   **A library that you need is async only**, such as an async database driver. An
    [`async def` handler](#async-handlers) can call it, under either kind of server.
-   **Your hosting expects an ASGI app**, or the site has to run beside something that needs one, such as a
    [WebSocket endpoint](#next-to-async-code).
-   **Many requests wait at once, for a long time**, and a thread for each would be too many.

## Async handlers

`main()` can be an `async def`, and so can `app_map()`. Cylinder awaits it, and everything else is as it is
for a plain function: the parameters, what it returns, and the rules in [Handlers](handlers.md).

```python
# users/{user_id}.page.get.py
async def main(user_id, db, abort):
    user = await db.fetch_user(user_id)
    if user is None:
        abort(404)
    return f"Hello {user.name}"
```

Plain and async files mix freely, in one site and in one request, under either kind of server.

Under a WSGI server, `get_app()` runs the coroutines of a request in an event loop of the request's own. It
makes the loop the first time the request awaits something, and closes it once the request has been
answered. So a connection that an async `app_map()` opens can be used by the page of the same request, but
not by another request, and a task that a handler starts and does not await is cancelled when the loop
closes. That is how a sync site calls an async library. It brings no extra concurrency: the request holds
its server thread from start to finish.

## Running under an ASGI server

`cylinder.get_asgi_app()` takes the same arguments as `get_app()`, and returns an ASGI application for
servers such as Uvicorn or Hypercorn:

```python
# cylinder_main.py
import cylinder

def app_map(request):
    return "my_webapps", "webapp1"

app = cylinder.get_asgi_app(app_map)
```

Then point the server at it, for example `uvicorn cylinder_main:app`. The same site runs under either app.

These were checked on Uvicorn 0.55 on Linux and Windows, and on Hypercorn 0.18 on Windows: plain and async
pages, hooks, and error handlers, form and JSON posts, uploads with and without a `Content-Length`, static
files with conditional and range requests, `HEAD`, redirects, responses streamed a piece at a time,
forwarding headers, a root path, a client that leaves during an upload, and cleanup callbacks. On Linux,
Uvicorn was checked both with the uvloop and httptools that `uvicorn[standard]` installs and without them.

### Where the code runs

| Code                              | Under `get_app()` (WSGI)     | Under `get_asgi_app()` (ASGI) |
| --------------------------------- | ---------------------------- | ----------------------------- |
| A plain `main()` or `app_map()`   | The server's thread          | A worker thread               |
| An `async def`                    | The request's own event loop | The server's event loop       |
| The top of a handler file         | The server's thread          | A worker thread               |
| Each piece of a streamed body     | The server's thread          | A worker thread               |
| What `call_on_close()` registered | The server's thread          | A worker thread               |

Under ASGI only `async def` code runs on the event loop, so a plain function, or an import at the top of a
file, that takes time does not hold up other requests. A request holds no thread while its async code
waits. The plain functions of requests run at the same time on worker threads, so what they share needs the
same care as under a threaded WSGI server: see [Thread safety](operations.md#thread-safety).

Wherever each part runs, a [`ContextVar`](https://docs.python.org/3/library/contextvars.html) that
`app_map()`, a hook, or a handler sets is seen by the code that runs after it in the same request, as it is
where the whole request runs on one thread. So a hook can bind a value for logging or tracing, and the
page, its streamed body, and Cylinder's own log lines see it. Under ASGI all of a request runs in one
context, so a token that `var.set()` returns in one file can be reset in another, as OpenTelemetry's
`detach()` does in a late hook for what `attach()` bound in an early one. Under WSGI an `async def` runs in
a copy of the context, and a token that it gets is good in that file only.

### Worker threads

The worker threads are the event loop's default pool, which has `min(32, os.cpu_count() + 4)` threads.
Every request needs one, async pages too: `app_map()` and the top of each handler file run there. So when
every thread is busy, with plain handlers that wait on a database or read a slow upload, every other
request waits as well.

Uvicorn has no command-line option for the pool. To give it more threads, start Uvicorn from Python, with
an event loop of your own making:

```python
# cylinder_main.py
import asyncio
from concurrent.futures import ThreadPoolExecutor

import cylinder

def app_map(request):
    return "my_webapps", "webapp1"

app = cylinder.get_asgi_app(app_map)

def new_loop():
    loop = asyncio.new_event_loop()
    loop.set_default_executor(ThreadPoolExecutor(100))
    return loop

if __name__ == "__main__":
    import uvicorn

    uvicorn.run("cylinder_main:app", loop="cylinder_main:new_loop")
```

Run it with `python cylinder_main.py`. A waiting thread costs little, so a few hundred is reasonable, as
under Waitress. Each process that `uvicorn.run(..., workers=4)` starts makes its loop the same way. The
loop above is asyncio's own: where uvloop is installed, make it with `uvloop.new_event_loop()` to keep it.
On Linux with 16 cores, 60 requests at once to a page that sleeps for a second took 3 seconds with the
default pool of 20 threads, and 1.1 seconds with this one.

### Reading the body

-   **An async page handler is given a body that has arrived in full.** Werkzeug reads a body as a file,
    and code on the event loop cannot wait for more of it to arrive. So Cylinder receives the whole body,
    into memory, before an async page handler runs, whether or not the handler reads it, and for a `GET` as
    well as a `POST`. A page that takes large uploads is a plain function, which reads the body as it
    arrives through [`request.stream`](operations.md#streaming-a-request). Uvicorn has no setting that
    limits the size of a request, so in front of a site with an async page, set the limit in the proxy, or
    check that your server has one: see [Request size](security.md#request-size). Without one, a client can
    fill the memory with a single request. An early hook can also set Werkzeug's
    `request.max_content_length`: Cylinder stops receiving a body that grows past it, and the request gets
    a `413`, as a plain page that reads past it does.
-   **A hook or an error handler that reads the body is a plain function.** An async one runs on the event
    loop, which cannot wait for the body. Reading a body there that has not arrived raises a
    `RuntimeError`, and the request gets a `500`. See
    [When a hook or an error handler needs the body](handlers.md#when-a-hook-or-an-error-handler-needs-the-body).
-   **The body is read in `main()`, and not in a streamed response.** Once the response has started, what
    is left of the body is received only to learn when the client leaves, and a read raises a
    `RuntimeError`.
-   **A client that leaves before the body being read has arrived is a `400`**, Werkzeug's
    `ClientDisconnected`.
-   **A body sent without a `Content-Length` is read**, as one sent with it is.

Under WSGI, either kind of handler reads the body as the server gives it.

### Streamed responses

A [streamed body](operations.md#streaming-a-response) is a plain generator. An async generator is not one
that a server can send: the request fails after its status has gone out, and no error handler runs. Under
ASGI each piece is made on a worker thread, so a generator that waits does not hold up the event loop,
though it holds a thread while it waits. When the client leaves, the generator is closed once it has made
the piece that it is making. So it is when the server cancels the request, as Uvicorn does once
`--timeout-graceful-shutdown` runs out, and then nothing more is sent.

### Cleaning up

What [`response.call_on_close()`](composition.md#cleaning-up-after-a-request) registered runs once the last
of the body has been sent. ASGI has no step in which the server closes a response, as a WSGI server does.
It runs as well where nothing more can be sent: when the client has gone, and when the server cancels the
request before it has been answered.

A cleanup function is a plain function. One that is an `async def` never runs: its coroutine is made and
dropped, and Python warns that it was never awaited. That holds under WSGI too, where the request's event
loop is closed before the body is sent. Release an async resource in the `main()` that took it, in a `try`
and `finally`.

### What else differs under ASGI

-   **Forwarding headers are the server's to read.** `ProxyFix` wraps a WSGI app. Under an ASGI server, use
    its own setting for the proxies it trusts: Uvicorn's `--forwarded-allow-ips`, which trusts `127.0.0.1`
    unless it is told otherwise, or Hypercorn's `ProxyFixMiddleware`, without which Hypercorn reads none.
-   **A header whose name has an underscore is dropped**, as Waitress and Gunicorn drop it: see
    [Behind a proxy](security.md#behind-a-proxy).
-   **A slow log handler holds up every request.** Cylinder logs from the event loop, where the code of
    every request waits its turn, so a handler that writes to a slow disk or a network stalls them all.
    Give it a thread of its own, as [A slow log handler](operations.md#a-slow-log-handler) shows.
-   **Cylinder answers HTTP requests only.** WebSockets belong to the async app that it is
    [mounted in](#next-to-async-code). A WebSocket that reaches Cylinder is refused with a `403`. To the
    lifespan messages, in which a server says that it starts and that it stops, Cylinder answers at once,
    having nothing to do at either.

### Next to async code

To put a Cylinder site beside something that it does not handle, such as a WebSocket endpoint, mount it in
an async framework. With [Starlette](https://www.starlette.io/):

```python
import cylinder
from starlette.applications import Starlette
from starlette.routing import Mount, WebSocketRoute

def app_map(request):
    return "my_webapps", "webapp1"

async def echo(websocket):
    await websocket.accept()
    async for message in websocket.iter_text():
        await websocket.send_text(f"echo: {message}")

asgi_app = Starlette(
    routes=[
        WebSocketRoute("/ws", echo),
        Mount("/", app=cylinder.get_asgi_app(app_map)),
    ]
)
```

`/ws` is handled by the async endpoint, and every other URL goes to Cylinder. Mounted under a path, such as
`/site`, the site serves the URLs beneath it, and `request.root_path` is `/site`. Both were checked with
Starlette 1.10 on Uvicorn 0.55.

## Testing

The app of `get_asgi_app()` has the same [test client](testing.md), so a test reads the same for either
app. The client runs each request to the end in an event loop of its own, so cleanup callbacks have run
before it returns.

Call the client from a plain test function, and not from an `async def` one. Inside a running event loop
the client of the ASGI app raises a `RuntimeError`, and under `get_app()` an async handler is a `500`.

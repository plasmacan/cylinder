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
answered. So a task that a handler starts and does not await is cancelled when the loop closes. That is how
a sync site calls an async library. The request holds its server thread from start to finish, as a sync one
does. For async code that many requests run at once, serve the site with
[`get_asgi_app()`](#running-under-an-asgi-server).

An async client or pool works only on the event loop that it was made on, so under `get_app()` it lasts for
one request. Make it in an async `app_map()`, and the page of the same request can use it. One that is made
once and kept, such as an asyncpg pool or an `httpx.AsyncClient`, is for
[`get_asgi_app()`](#running-under-an-asgi-server), where the async code of every request runs on the
server's event loop: see [A client kept between requests](#a-client-kept-between-requests).

A `CancelledError` that a handler lets out where nothing cancelled the request, as when it awaits a task
that it cancelled itself, is a `500` like any other exception. In the
[`500` handler](errors.md#uncaught-exceptions), `e.original_exception` is then a `RuntimeError`, and its
`__cause__` is the `CancelledError`.

## Running under an ASGI server

`cylinder.get_asgi_app()` takes the same arguments as `get_app()`, and returns an ASGI application for
servers such as Uvicorn or Hypercorn. In `cylinder_main.py`:

```python
app = cylinder.get_asgi_app(app_map)
```

Then point the server at it, for example `uvicorn cylinder_main:app`. The same site runs under either app.
The app runs on asyncio, which is Hypercorn's own worker class, and not its Trio worker.

This is async as any ASGI framework runs it. Every `async def` of every request runs on the server's event
loop, and while one awaits a database or another service, the loop runs the others. Thousands of requests
can wait at once: in a test under Uvicorn on Linux, 10,000 requests waited on an async page together, every
one was answered, and a quick request to another page took under a millisecond, as it did with none
waiting.

### Where the code runs

| Code                              | Under `get_app()` (WSGI)     | Under `get_asgi_app()` (ASGI) |
| --------------------------------- | ---------------------------- | ----------------------------- |
| A plain `main()` or `app_map()`   | The server's thread          | The request's own thread      |
| An `async def`                    | The request's own event loop | The server's event loop       |
| The top of a handler file         | The server's thread          | The request's own thread      |
| Each piece of a streamed body     | The server's thread          | The request's own thread      |
| What `call_on_close()` registered | The server's thread          | The request's own thread      |

Under ASGI each request also has a thread of its own, for its plain code only, which runs there one call
after another, as it does on a WSGI server's thread. So an object that works only on the thread that made
it, such as a `sqlite3` connection that `app_map()` opens, can be used by the page, its streamed body, and
the cleanup. The thread costs a request about 0.2 milliseconds as it starts, and takes nothing from its
async code, which runs on the event loop at full speed. It keeps plain code off the loop too: a plain
function, or an import at the top of a file, that takes time does not hold up other requests. The plain
code of different requests runs at the same time, so what they share needs the same care as under a
threaded WSGI server: see [Thread safety](operations.md#thread-safety).

The thread is the request's own, so a `threading.local` is no place for what later requests use. A
connection that a site keeps in one for each thread, as it may under a WSGI server, is opened again for
every request under ASGI, and each is left for the garbage collector to close. Keep it in a pool, such as
[SQLAlchemy's engine](composition.md#databases-and-sqlalchemy).

Wherever each part runs, a [`ContextVar`](https://docs.python.org/3/library/contextvars.html) that
`app_map()`, a hook, or a handler sets is seen by the code that runs after it in the same request. So a
hook can bind a value for logging or tracing, and the page, its streamed body, and Cylinder's own log lines
see it. A token that `var.set()` returns in one file can be reset in another, as OpenTelemetry's `detach()`
does in a late hook, except under WSGI where either of the two files is an `async def`.

Under ASGI a request starts with nothing that another request set. Under WSGI a value stays set in the
server's thread, and the next request that the thread takes sees it until something sets it again. So set
the variable in every request, and not only in some: a hook that binds the user only for a visitor who has
signed in would log the last one for a visitor who has not.

### A client kept between requests

Make an async client or pool that is kept between requests in an async `app_map()`, the first time that a
request needs it. Many, such as an asyncpg pool, can be made only by async code on the loop that they will
run on, which is not running yet when `cylinder_main.py` is imported, and Cylinder runs no code of the site
when the server starts. A lock keeps two requests that come at once from making one each:

```python
import asyncio

import asyncpg

pool = None
pool_lock = asyncio.Lock()

async def app_map(request):
    global pool
    async with pool_lock:
        if pool is None:
            pool = await asyncpg.create_pool(DATABASE_URL)
    return "my_webapps", "webapp1", {"db": pool}
```

### Threads

A request keeps its thread until it has been answered, also while its async code waits. A waiting thread
does no work and costs about 20 KB, so thousands of requests can be in progress at once, as the test above
shows. Uvicorn sets no limit on them: give it one with `--limit-concurrency`, past which it answers `503`.

**Put a proxy that buffers request bodies in front of Uvicorn.** A plain page that reads the body holds its
request until the last byte arrives. So does an async page, whether or not it reads the body, because
[all of it is received](#reading-the-body) before the page runs. Uvicorn sets no time limit on that, so a
few clients that send slowly can take up the limit. Waitress reads the whole body before a thread takes the
request. nginx does the same by default.

### Reading the body

-   **An async page handler is given a body that has arrived in full.** Code on the event loop cannot wait
    for more of a body to arrive, so Cylinder receives all of it, into memory, before an async page handler
    runs, whether or not the handler reads it. A body that grows past 16 MiB is a `413`, and so is one
    whose `Content-Length` is larger, before any of it is received. An early hook that sets Werkzeug's
    `request.max_content_length` sets another limit, higher or lower. A page that takes large uploads is a
    plain function, which reads the body as it arrives through
    [`request.stream`](operations.md#streaming-a-request). Uvicorn has no limit on the size of a request,
    so set one in the proxy too: see [Request size](security.md#request-size).
-   **`app_map()`, a hook, or an error handler that reads the body is a plain function.** An async one runs
    on the event loop, which cannot wait for the body. Reading a body there that has not arrived raises a
    `RuntimeError`, and the request gets a `500`. See
    [When a hook or an error handler needs the body](handlers.md#when-a-hook-or-an-error-handler-needs-the-body).
-   **The body is read in `main()`, and not in a streamed response.** Once the response has started, a read
    raises a `RuntimeError`.

Under WSGI, either kind of handler reads the body as the server gives it.

### Streamed responses

A [streamed body](operations.md#streaming-a-response) is a plain generator, or anything else that `for`
reads, under either app. A file that aiofiles opens is read with `async for`, so a plain file takes its
place. Under ASGI each piece is made on the request's thread, so a generator that waits does not hold up
the event loop. When the client leaves, or the server cancels the request, the generator is closed once it
has made the piece that it is making.

### Cleaning up

What [`response.call_on_close()`](composition.md#cleaning-up-after-a-request) registered runs once the last
of the body has been sent. ASGI has no step in which the server closes a response, as a WSGI server does.
It runs as well where nothing more can be sent: when the client has gone, and when the server cancels the
request before it has been answered.

A cleanup function is a plain function, under either app. An async resource is released in the `main()`
that took it, in a `try` and `finally`.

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
from starlette.applications import Starlette
from starlette.routing import Mount, WebSocketRoute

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
`/site`, the site serves the URLs beneath it, and `request.root_path` is `/site`.

## Testing

Test the site with the [test client](testing.md) of `get_app()`, whichever app serves it. The same files
answer in the same way under either app, apart from what this page lists, such as a streamed body that
reads the request, which only the ASGI app refuses. Call the client from a plain test function: the app
makes an event loop for a request's async code, which it does outside one that is running.

A site that keeps an async client between requests is tested under `get_asgi_app()`, as it is served, with
a client that sends every request of the tests from one event loop, such as `httpx.ASGITransport`.

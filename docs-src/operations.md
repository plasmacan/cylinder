# Operations

## Reloading and restarts

Cylinder has no development mode. Page handlers, hooks, and error handlers are loaded when a request
arrives, so a change to one of those files takes effect on the next request, in development and in
production alike. So does a file that is added, removed, or renamed, static files included.

Cylinder notices a change to a file by a new modification time or size, and a file that is added, removed,
or renamed by a new modification time of its directory. A deployment tool that puts those back hides its
changes until a restart.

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
work, and keep a production server for everything else. The end of `cylinder_main.py` becomes:

```python
if __name__ == "__main__":
    import sys
    from werkzeug.serving import run_simple

    if "--dev" in sys.argv:
        run_simple("127.0.0.1", 8080, app, use_reloader=True, exclude_patterns=["*/my_webapps/*"])
    else:
        waitress.serve(app, host="127.0.0.1", port=8080)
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

The Werkzeug server is for development only. [Deployment](deployment.md) covers production.

## Logging

Every handler can ask for `logger`, a standard Python logger:

```python
def main(response, logger):
    logger.info("building the report")
    return "done"
```

Cylinder also logs each request itself: a line when it arrives and a line with the status and duration when
it completes. It logs the traceback of every [uncaught exception](errors.md#uncaught-exceptions) at the
`ERROR` level, whether or not an error handler answers for it, so a log kept at `INFO` or `WARNING` still
has every traceback.

### Request IDs

Every log record carries a request ID, so all the records for one request can be found together. By default
Cylinder generates the ID. If your proxy or CDN already assigns one, tell Cylinder which header carries it:

```python
app = cylinder.get_app(app_map, request_id_header="X-Request-ID")
```

Cloudflare, for example, uses `Cf-Ray`. If the header is missing from a request, Cylinder generates an ID
for it.

Cylinder uses the value of the header as it arrives, so name a header only if your proxy sets it on every
request and replaces one that a client sent. A header that reaches the app as the client wrote it lets the
client choose the ID that its requests are logged under: the ID of someone else's request, or any text it
likes. Not every proxy replaces the header unless it is told to. In nginx,
`proxy_set_header X-Request-ID $request_id;` does. With no proxy in front of the app, leave
`request_id_header` out.

`app_map()` and every handler can ask for the ID as `request_id`. A `500` handler can give it to the
visitor, so that the log lines of a report can be found:

```python
# webapp1.500.py
def main(request_id):
    return f"Something went wrong. To report it, quote {request_id}."
```

With a `request_id_header`, the ID is the value of that header, so escape it as you would any other text
that you put in HTML.

### Where logs go

Two options on `get_app()` control output:

-   `log_level` sets the level. It defaults to `logging.DEBUG`, which writes how each request was routed:
    each hook and handler it was passed to, and how long each took. That is what you want while you build a
    site. `logging.INFO` writes one line for each request, and is a common choice in production.
-   `log_handler` sets the destination. It defaults to a `StreamHandler` writing to standard error. Pass
    any `logging.Handler`: a file handler, an SMTP handler, or `logging.NullHandler()` to silence logging.

To change the format, give the handler a formatter of its own before you pass it. A handler that has one
keeps it, and one that has none is given Cylinder's. This handler has the format that Cylinder gives:

```python
import cylinder
import logging
import sys

log_handler = logging.StreamHandler(sys.stderr)
log_handler.setFormatter(logging.Formatter(
    "%(levelname)s %(timestamp)s %(filename)s:%(lineno)s %(request_id)s\n    %(message)s\n"
))
app = cylinder.get_app(app_map, log_handler=log_handler)
```

`request_id` and `timestamp` are fields that Cylinder adds to each record, so any formatter can use them.
`timestamp` is the time of the record with its microseconds and its offset from UTC, such as
`2026-01-31T14:33:05.983273-05:00`.

Logging is set up once for the whole process. Every app logs through the same logger, named `cylinder`, so
if `get_app()` is called more than once, the `log_level` and `log_handler` of the latest call apply to all
of the apps. To serve several sites from one process, use one app and choose the site in
[`app_map()`](routing.md#several-sites-from-one-process).

### Sending the records to the root logger

`get_app()` sets up the `cylinder` logger by itself. It takes off any handler that was on that logger
before, and keeps its records from going on to the root logger. So each line is written once, even where
the root logger is set up afterwards, as `waitress.serve()` does when it calls `logging.basicConfig()`.

To have the handlers of the root logger write Cylinder's records instead, as a library that collects logs
may have set up, give Cylinder a handler that writes nothing and let the records go on:

```python
import logging

import cylinder

app = cylinder.get_app(app_map, log_handler=logging.NullHandler())
logging.getLogger("cylinder").propagate = True
```

The records are then in the format of those handlers. A record that is logged through `logger.getChild()`
does not have the fields `request_id` and `timestamp` there.

### A slow log handler

Cylinder writes each log record as it is logged, on the thread that serves the request. The lines of a
request are written by the time its response is returned. With the default handler, or a file, writing a
line takes a few tens of microseconds.

A handler that waits for something holds the response up while it waits. One that sends each record over
the network, such as [`HTTPHandler`](https://docs.python.org/3/library/logging.handlers.html#httphandler),
is the usual example. Give a handler like that a thread of its own, with the
[`QueueHandler` and `QueueListener`](https://docs.python.org/3/library/logging.handlers.html#queuehandler)
of the standard library:

```python
import atexit
import logging
import logging.handlers
import queue

import cylinder

slow_handler = logging.handlers.HTTPHandler("logs.example.com", "/collect", method="POST", secure=True)
log_queue = queue.SimpleQueue()
listener = logging.handlers.QueueListener(log_queue, slow_handler)
listener.start()
atexit.register(listener.stop)  # sends what is still waiting when the process ends

log_handler = logging.handlers.QueueHandler(log_queue)
app = cylinder.get_app(app_map, log_handler=log_handler)
```

Cylinder gives the `QueueHandler` its format, or leaves it the formatter that you gave it. Each line is put
together on the thread that logged it, with its request ID, and the slow handler only has to send it.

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
streamed response but does not see its content. A late hook that reads `response.data` waits for every
piece and holds them all in memory, and for a stream that does not end it waits for ever. One that reads
the body, to make an `ETag` for example, checks `response.is_streamed` first.

If the generator uses a resource that must be released afterwards, register the cleanup with
[`response.call_on_close()`](composition.md#cleaning-up-after-a-request), which runs after the last piece
has been sent, or release it in a `finally` in the generator, rather than after the last `yield`. Where the
response has a `Content-Length`, a server may stop asking for more once it has sent that much, as PEP 3333
asks of a WSGI server. The generator is closed then, so its `finally` runs. It is closed as well when the
client leaves, once the server learns of it.

A generator runs after Cylinder has answered. An exception in it is not a `500`, because the status has
been sent: no error handler runs, Cylinder does not log it, and the server reports it. The line that
Cylinder logs for the request has the time until the body starts, and not the time to send it.

### Server-sent events

A page hears of something as it happens through a stream that does not end:
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events), which a browser
reads with `EventSource`. The page handler gives the stream its type:

```python
def main(request, response, store, bell):
    response.mimetype = "text/event-stream"
    response.response = stream(store, bell, request.headers.get("Last-Event-ID"))
    return response
```

`store` and `bell` are [extra parameters](composition.md#extra-parameters-on-main). The stream is a
generator in an ordinary module:

```python
import json
import re
import threading

class Bell:
    """Wakes every open stream once a message has been stored."""

    def __init__(self):
        self.rings = 0
        self._rung = threading.Condition()

    def ring(self):
        with self._rung:
            self.rings += 1
            self._rung.notify_all()

    def wait(self, rings):
        with self._rung:
            return self._rung.wait_for(lambda: self.rings != rings, 15)

def stream(store, bell, last_event_id):
    after = int(last_event_id) if re.fullmatch(r"[0-9]{1,18}", last_event_id or "") else 0
    yield ": open\n\n"
    while True:
        rings = bell.rings
        for message in store.messages(after):
            after = message["id"]
            yield f"id: {after}\ndata: {json.dumps(message)}\n\n"
        if not bell.wait(rings):
            yield ": ping\n\n"
```

The handler that stores a message calls `bell.ring()`.

-   **The database is the record, and the bell says when to look at it.** No stream keeps a queue of its
    own, so there is nothing to clean up when a client leaves. `EventSource` reconnects by itself and sends
    the `id` of the last event that it had, so the same query gives it what it missed.
-   **Say something at once.** A WSGI server sends the headers with the first piece of the body, and
    `EventSource` opens only once it has them. A stream with nothing to say yet would leave the page
    connecting until the first ping, so it starts with `: open`, a comment, which `EventSource` ignores.
-   **Send something every few seconds.** A stream is closed only once it has made a piece, so one that
    waits for an event that does not come holds its thread after its client has gone. The ping, a line that
    `EventSource` ignores, also keeps a quiet connection from being closed by a proxy or by Waitress, which
    closes one after two minutes. Behind nginx, turn off `proxy_buffering` for the stream, or each event
    waits in nginx's buffer.
-   **Each open stream holds a thread.** Give the server a thread for each visitor who may have the page
    open, as [Many slow requests at once](deployment.md#many-slow-requests-at-once) says, and connections
    to match. The werkzeug development server needs `threaded=True`, or one stream holds up every other
    request.
-   **A browser opens about six HTTP/1.1 connections to a site**, across all of its tabs, and each open
    stream holds one. Over HTTP/2 the streams share one connection, so serve the site through a
    [reverse proxy](deployment.md#behind-a-reverse-proxy) that speaks it.
-   **A bell rings in its own process.** Where a server runs several processes, wake their streams through
    something that they all hear, such as PostgreSQL's `LISTEN` and `NOTIFY` or Redis.
-   **A test reads the stream a piece at a time.** `client.get(url, buffered=False)` returns before the
    body is made. Take the events from `iter(response.response)` and call `response.close()` at the end.

The [chat room](https://github.com/plasmacan/cylinder/tree/main/examples/chat) in the repository is a whole
app built this way, with SQLite and an admin page.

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
same time, on threads or in separate processes, depending on the server. Waitress uses threads, and
[Many slow requests at once](deployment.md#many-slow-requests-at-once) covers how many.

Cylinder itself keeps nothing of one request for the next. What it keeps between requests, the compiled
code of handler files and the listings of directories,
[changes nothing that a request sees](design.md#what-is-kept-between-requests). If your application shares
something between requests that is not safe to use concurrently, protect it. Pass a lock in through
`app_map()`:

```python
import threading

lock = threading.Lock()

def app_map(request):
    return "my_webapps", "webapp1", {"lock": lock}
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

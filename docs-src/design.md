# Design notes

Cylinder is [one file](https://github.com/plasmacan/cylinder/blob/main/src/cylinder.py). This page is for
someone who reads or changes that file. The comments in the file say what the code does. This page says why
it is written that way, where the reason is longer than a comment should be: what was measured, and what
was considered and not done.

How to use Cylinder is in the guide, and what it promises is in the
[reference](reference.md#what-is-promised).

## A request from start to finish

`get_app()` returns a WSGI app, and `get_asgi_app()` an ASGI app. For every request, either one runs
`respond()`, which runs `run_files()`, which:

1.  calls `app_map()`, which chooses the site
2.  walks from the site down the URL, in `find_levels()`
3.  finds the files of the early hooks and the page for the request, in `get_processors()`, and runs none
    of them
4.  runs the early hooks and then the page, each through `process_module()`
5.  turns whatever was raised into a response, in `handle_error()`
6.  runs the late hooks of every level that the walk reached

`respond()` then gives the response to the server, logs the request, and returns the body for the server to
send. [The order a request runs in](reference.md#the-order-a-request-runs-in) says the same from the
outside.

## One core for WSGI and ASGI

`respond()` is a coroutine that answers a request, and `get_app()` and `get_asgi_app()` each wrap it for
the protocol of a server. It is given `start_response`, which it awaits where a WSGI app calls it, and
`call()`, which it awaits to run code of the webapp. Each wrapper has a `call()` of its own, and that is
where the two differ. A copy of the core for ASGI was not written: every fix to how a request is answered
would have had to be made twice. The whole suite runs against both apps, which holds them to one behaviour.

-   **Under WSGI, `respond()` runs without an event loop.** Its `call()` runs a function where it is, so
    nothing that `respond()` awaits ever waits, and `run_in_one_step()` takes it to the end in one step. On
    Windows, `asyncio.run()` for each request took about 270 microseconds, about as long as a small page
    takes to serve, and `asyncio.Runner.run()` 14. It also runs in the server's own context, so what
    `respond()` sets in `request_state` is still set while the server sends the body.
-   **Under WSGI, an event loop is made for a coroutine only**, by the runner of the request, and the rest
    of the request's coroutines run in it, so that what one opens another can use. A runner in a `with`
    statement makes its loop at the start, which made every request in a benchmark take twice as long. It
    is given a loop factory: without one, a runner sets its loop as the thread's, and unsets it when it
    closes, which took away a loop that the server or a test had set there.
-   **Under WSGI, a coroutine runs in a copy of the context**, because a runner cannot run it in the
    context that the server's thread is in. `keep_context()` sets each variable back once it returns or
    raises, so an error handler sees what a failing hook set. A token is good only in the context that it
    came from, so none passes between an async file and another file.
-   **Under WSGI, what a coroutine raises is kept out of the runner's task.** `catch_into()` puts it in a
    list, and `call()` takes it out to raise it. A task keeps what its coroutine raises, and the frames of
    the event loop that ran the task, which keep the task, are among the frames of the exception. So an
    async page that failed, or called `abort()`, kept what it held, such as a connection from a pool, until
    the garbage collector ran. Under ASGI the request's own task awaits the coroutine and answers what it
    raises, so that task ends without it.
-   **Under ASGI, all sync code runs on a thread**: `app_map()`, the top of a handler file, a `main()`, the
    chunks of a streamed body, and what `call_on_close()` registered. A hang there must not hold up the
    other requests, and a sync `main()` can read the body as it arrives only from a thread, where
    `ReceivedBody` waits while the event loop receives. A trip to a thread took about 50 microseconds on
    Windows, so a body in memory is sent without one, and `static_file()` reads a file in chunks of 64 KiB:
    a file of 16 megabytes took 87 milliseconds to send in chunks of 16 KiB, and 32 in chunks of 64.
-   **Under ASGI, each request has a thread of its own**, which runs all of its sync code, one call after
    another, as a WSGI server's thread does. In the event loop's pool, which the requests shared, each call
    took whichever thread was free. Then an object that works only on the thread that made it failed: a
    `sqlite3` connection that `app_map()` opened, as the guide shows, was a `500` in the page and could not
    be closed, in 19 of 20 requests made at once. A `threading.local`, or SQLAlchemy's `scoped_session`,
    gave a file another value than the file before it, and an `RLock` that a hook took could not be
    released in a late hook. Django runs the sync code of a request on a thread of its own for the same
    reason. A thread for each request also means no pool to run out of, which is left to the server's limit
    on requests at once. It costs little, and nothing of the async code: measured in December 2026 under
    Uvicorn with uvloop on Linux, with 10,000 requests waiting at once on an async page, each request took
    about 40 KB, of which 20 KB was its thread, and a quick request to another page took 0.78 ms against
    0.71 with none waiting. A thread took 0.15 to 0.2 milliseconds of CPU a request, about a sixth of what
    Cylinder spends on one. Shared by the requests, a pool of threads would have saved those 20 KB a
    request and the 0.15 to 0.2 milliseconds, and given up the guarantee above.
-   **Under ASGI, the walk through the directories stays on the event loop.** It reads listings that are
    kept, and makes a `stat()` for each level, which takes less than a trip to a thread.
-   **Under ASGI, all of a request runs in one context.** `respond()` runs in a task of its own, and what
    it runs on its thread runs in that same context, and not in a copy. So a token that `var.set()` returns
    in one file can be reset in another, as OpenTelemetry's `detach()` does in a late hook. Copies with
    each variable set back afterwards, as asgiref makes, lose the token.
-   **The task returns a `SystemExit` or a `KeyboardInterrupt`**, and `app()` raises it, in the server's
    own task. asyncio raises either one out of the event loop from the task that it is raised in, so a
    handler that called `sys.exit()` stopped Uvicorn, with every request in progress, and its log had a
    `CancelledError` and nothing of the `SystemExit`. Raised by `app()`, it reaches the server as from any
    ASGI app: Uvicorn logs it, answers `500`, and goes on.
-   **The task and its thread take turns in the context**, in `run_in_thread()`, because a context can be
    entered by one thread at a time. The thread starts once the task has stopped to wait for it, and the
    task is not woken until the thread is done, not even to be cancelled: woken early, it could not enter
    its context. So a cancellation, as Uvicorn's at the end of `--timeout-graceful-shutdown`, is raised
    once the thread returns, and then the body is closed and its cleanup runs. A thread that never returns
    holds the cancellation back, but Python cannot stop a thread, and does not exit until it has. The
    future is given the error of a thread that cannot be started, so that work that never runs does not
    hold the task for ever. A cancellation adds a callback to the future, which closes a coroutine that the
    thread returned, and the future keeps one however often it is cancelled. A cancel scope of anyio, which
    a timeout or a middleware of Starlette puts around an app, cancels a task again on every pass of the
    event loop until the task has ended. Each time added one more: hundreds of thousands for each second
    that the thread ran, all of them run by the event loop once it was done.
-   **A `StopIteration` from sync code is made a `RuntimeError`**, in `call_sync_code()`, as Python makes
    it of one that a coroutine raises. A future cannot hold one, and before Python 3.13 the future that
    asyncio makes for the work of a thread refused it and was never done. A page that called `next()` on a
    generator that found nothing then kept its request and its thread for ever, and Uvicorn could not shut
    down.
-   **A `CancelledError` that cancels nothing is made a `RuntimeError`**, under either app. Code raises one
    when it awaits what was cancelled: a task that it cancelled itself, or a future that a library
    cancelled when its connection broke. It is not an `Exception`, so nothing answered it: it went to the
    server, past the `500` handler and the late hooks, and Cylinder's log had no traceback. Uvicorn
    answered with a page of its own, and Werkzeug's development server closed the connection without a
    word. `await_async_code()` asks the task that awaits the code whether it has been cancelled, because
    then the error is the cancellation, and is raised as it is: an ASGI server cancels the task of a
    request, and for Ctrl+C Python cancels the task that the runner made under `get_app()`. Sync code
    raises one from an `asyncio.run()` of its own, where it never cancels the request, so
    `call_sync_code()` makes a `RuntimeError` of every one.
-   **`run_in_thread()` returns the future, and does not await it.** No frame of its own then holds what
    the code raised, and a handler that fails lets go at once of what it held, such as a connection from a
    pool, and not when the garbage collector runs.
-   **Under ASGI, a body ends as soon as the client has all of it**: at its `Content-Length`, and at the
    start where HTTP has no body. A client can close the connection then, and Hypercorn logged a request
    twice where the end came a trip to a thread later. Nothing more is asked of the body, as PEP 3333 asks
    of a WSGI server. A body that is longer than its `Content-Length` is cut there, as a WSGI server cuts
    it. Given the chunk that went past it, Uvicorn raised from `send()` before writing any of it: the
    client had less of the body than it was told, for a request that Cylinder had logged as a `200`.
-   **Under ASGI, a streamed body stops when the client leaves.** Uvicorn takes what is sent to a client
    that has gone without a word, and says that it has gone only from `receive()`. So the event loop waits
    on `receive()` while the request's thread makes each chunk. What arrives of the request body meanwhile
    is thrown away, so that a large body sent with a `GET` cannot fill the memory, and a generator that
    reads the body raises.
-   **Under ASGI, an `OSError` from `send()` means that the client has gone**, as the ASGI spec says. The
    request has been answered, and there is no one to tell, so it is no error.
-   **Under ASGI, a header whose name has an underscore is dropped**, as Waitress, Gunicorn, and Werkzeug's
    development server drop it. In the WSGI environment `X_Real_Ip` and `X-Real-Ip` are one name, so a
    client could add its own value to a header that the proxy replaces.
-   **Under ASGI, the WSGI environment has every key that PEP 3333 asks a server for**, so that code that
    reads one, or hands the environment on to another WSGI app, works under either app.
-   **Under ASGI, the spaces and tabs around the value of a header are not sent.** HTTP reads them as no
    part of the value, and h11, which Hypercorn uses, refuses a value that has them.
-   **Under ASGI, a WebSocket is refused with a `403`**, by closing it before it is accepted. Raised, it
    was a traceback in the server's log for a request that any client can send.
-   **An async page handler is given the whole body.** Werkzeug reads a body as a file, with no `await`, so
    code on the event loop cannot wait for it. Before a page is the one place where Cylinder knows that the
    body may be read. It is received up to `request.max_content_length`, past which it is a `413`. Where
    that is not set, the limit is 16 MiB. Without one, a client could send a body of any size, even with a
    `GET`, to an async page that never reads it, and the body filled the memory.
-   **The ASGI app has no test client.** Its test client would be the one framework code that never runs
    while a request is served. The tests keep one, in `tests/conftest.py`, and a user tests a site with the
    client of `get_app()`, which the suite holds to the same behaviour.

## What is known of a request

What Cylinder knows of the request that it is answering, its ID, levels, and segments, is in
`request_state`, a `ContextVar`. So `find_files()` and `static_file()` read the levels without being passed
them, and a log record carries the ID. It is still set when `respond()` returns, so that a streamed body
and what `call_on_close()` runs log under the ID of their request.

## A name is looked up in a listing

To find the file for a URL, Cylinder never asks the filesystem whether a name is there. It reads the
directory, in `list_directory()`, and looks the name up in what it read.

A filesystem often opens a file by more than one spelling of its name: in another letter case on Windows
and macOS, and on Windows by a short name or with a dot added to the end. If a name from a URL were handed
to the filesystem, `/ADMIN/report` could be served without the hook that was written for `/admin`. A
listing has each name once, in the spelling it has on disk, so a file is found by one URL only.

-   **Nothing is found through a link.** A listing leaves links out. A junction on Windows is called a
    directory, so `is_windows_link()` looks at its tag, which comes with the listing and costs no second
    question to the disk.
-   **The directory that holds a site may be spelled in any way, and nothing below it may.** Nothing lists
    that directory, where every search starts, so `site_dir` is resolved with `os.path.realpath()`.
-   **The name of a site is one name, and not a path.** `site_name` is looked up in the listing of
    `site_dir`. A path would let a site start below the hooks at its root, or outside `site_dir`, and its
    directories would be the one thing that the filesystem is asked about.
-   **A request sees one state of each directory.** `find_levels()` reads each directory on the way down
    once, and everything that is looked up afterwards is looked up in what it read.
-   **The walk stops at the first segment that is not a directory under that exact name**, so the work that
    a request causes depends on how deep the site is, and not on how long a URL a client sends.
-   **Each level is kept as soon as it is found**, so an error on the way down, such as a placeholder that
    is refused, is answered by the `500` handler and the late hooks of the levels that were reached.

Two details of the walk are there because of Windows. A path is built as a string, and not with
`os.path.join()` or the `/` of `pathlib`, which read a name such as `D:foo` as a path on another drive. And
`os.path.realpath()` is called directly: `pathlib.Path.resolve()` calls it too, and took half as long
again.

## What a file server does not send

**A Python file is sent.** A file is public only where a handler serves it, so a rule against every Python
file guards little that the handler's place does not, and it keeps a page from loading Python that runs in
the browser.

**A handler file is not sent, and neither is a copy of one.** A file server at the root of a site would
otherwise send the source of every hook and page. A name is not sent if it has the part that says what a
handler file is, in any letter case, with `.py` anywhere after it, so that `admin.hook.early - Copy.py` is
kept back as well: `handler_source` is the check. A Python file with such a part in its name that is no
copy of a handler is not sent either, which is the safe side to be wrong on.

## A range is read from its first byte

`static_file()` reads the part of a file that it sends, and no other part. Werkzeug cuts a range out of a
body by reading the body from its start, which read all of a file of 64 megabytes for its last 864 bytes.
So `make_conditional()` is called first, and the body is set afterwards, from the range that it settled on.

**The file is opened before `static_file()` returns**, by running the generator up to the point where it
has opened the file. A file that cannot be opened, as one that another program has locked, then fails where
Cylinder answers it, and not in the server after it was given the headers of a `200`.

**The file is not handed to Werkzeug open.** That would be one line in place of the generator, but the file
would stay open until something closed the response, and Werkzeug's test client does not. The generator
closes the file once the last byte is read, or when it is closed or thrown away.

## What is kept between requests

Two things are, and both are speed-ups that change nothing a client can see:

-   the compiled code of each handler file, in `get_code()`, kept until the modification time or the size
    of the file changes
-   the listing of each directory, in `load_directory()`, kept until the modification time of the directory
    changes

This is what they are worth. The times are for one request that passes two early hooks, a page two
directories down, and a late hook, in microseconds, measured in December 2026 on one machine with Python
3.12.

|                                          | Linux | Windows |
| ---------------------------------------- | ----- | ------- |
| As it is                                 | 151   | 527     |
| Handler files compiled for every request | 384   | 1182    |
| Directories listed for every request     | 205   | 712     |

**The code is not taken from Python's own bytecode cache.** That cache compares modification times in whole
seconds, so it misses an edit that keeps the length of a file and is made within a second of the last one.

**Nothing is kept that was read in the last two seconds**, in `is_settled()`. A filesystem stamps a change
from a clock that moves in steps, and a second change in the same step leaves the time as it was, so a
request that came between two changes would keep what it read until a third. The step was measured at 4
milliseconds on Linux with ext4 and at under 1 on Windows with NTFS, and it is one or two seconds on some
older filesystems.

**The module of a handler file is not kept.** The code is compiled once and run for every request. A module
that was kept would be faster, and a variable at the top of a handler file would then be shared by every
request and every user. Data that leaks from one request to another is too easy to write and too hard to
notice, so each request gets a module of its own.
[What belongs at the top of a handler file](handlers.md#what-belongs-at-the-top-of-a-handler-file) says
what follows from that.

## A handler file is run when its turn comes

`process_module()` runs a file from its first line when the file is about to answer, and not when it is
found. So none of a page runs for a request that an early hook turns away, and a file that fails outside
`main()`, as one with a syntax error does, is answered where its `main()` would have failed: by the `500`
handler, after the hooks before it, and with the late hooks run on the answer.

**The files are not all run first as a check.** A late hook whose `main()` raises is found no sooner, so a
page could never count on it.

## An error is answered in one place

`process_module()` lets what a file raises go, and `answer_error()` makes a `500` of an exception that is
not an HTTP error, with the exception as its `original_exception`. Made in one place, it is made once,
whichever file raised, so `original_exception` is what was raised, even after the `500` handler has failed.
For a `StopIteration`, or a `CancelledError` that cancels nothing, it is the `RuntimeError` that was made
of it, whose `__cause__` is what was raised: see [One core for WSGI and ASGI](#one-core-for-wsgi-and-asgi).

`handle_error()` always answers. Where the `500` handler fails too, it answers with Werkzeug's page for a
`500`, which takes the place of the response as any error does, so the headers that were set are kept, the
late hooks run, and what was registered with `call_on_close()` runs.

**`respond()` still has an `except` of its own**, for a response that cannot be read or cannot be sent.
What the server is given is made inside it, with `get_wsgi_response()`, because Werkzeug reads a `Location`
as a URL only when it writes the headers. `unsendable_line()` looks there for what HTTP does not allow in
the status or a header, and for a header that only a server may send, because a server writes them after
`app()` has returned, where nothing can answer, and servers differ in what they do with it: Waitress sent a
control character as it was, and refused a `Connection`, which Uvicorn sent. Uvicorn sent nothing at all
for a control character, a status that is not from `200` to `599`, a `Content-Length` that is not a number,
or a `Transfer-Encoding`. A server that has refused a response takes the `500` only with the exception that
it raised, as PEP 3333 asks. An ASGI server takes no second start: once Uvicorn has refused one, it sends
nothing, which is why the head is checked before any server sees it.

**`respond()` closes a response that no server takes**, in its `finally`, which closes the ones that it
took the place of too, so that what was registered with `call_on_close()` runs. That is where an exception
that Python raises to stop a program goes by, where an ASGI server cancels the request, and where the
server refuses the `500` as well. The log says `no response` for it.

**The response of a request is the one in `params`, and nothing else keeps it.** A file is passed it from
there, and `replace_response()` puts the response of an error in its place there, once it has taken over
the headers and the cleanup of the one before. It was also passed from function to function, and the two
were kept the same by hand. Where they were not, the `500` of last resort closed the first response of the
request and not the latest, and what a hook had registered on that one with `call_on_close()` never ran.

**A redirect is made when `abort()` is called.** `HTTPRedirect` makes its response there, and reads the URL
with `iri_to_uri()`, as Werkzeug does when it writes the headers. So a redirect that cannot be sent fails
in the handler, where the `500` handler and the late hooks answer it. `answer_error()` sends a redirect as
it is, and so the response of `abort(response)`, and runs no error handler file for either.

## A handler file as a module

While the top-level code of a handler file runs, its module is in `sys.modules` under its `__name__`. Code
that makes a class often looks there for the module of the class. `dataclasses` does, to read an annotation
that is a string, and without the entry such a dataclass fails on Python 3.13 and older, and on 3.15 takes
a `ClassVar` for a field. The entry is taken out again when the code has run.

Two requests can run the top-level code of one file at once, and `sys.modules` has room for one module
under a name. The second module is named for the path with a number after it, such as
`users.page.get.py#2`. Three other ways were looked at:

-   **A lock for each file**, so that the name is always the path. A hook at the root of a site is on the
    path of every URL, so one hang at the top of that file would stop the whole site until a restart.
-   **A new name for every request.** Some things are kept under the name of a module for as long as the
    process runs, as the logger that `logging.getLogger(__name__)` makes is. Each request would leave one
    behind.
-   **One name, and no lock.** The second request then finds the module of the first, which may not have
    run as far. A `ClassVar` was taken for a field that way on Python 3.12 and on 3.15.

Cylinder's own log lines and errors name a handler file by its `__file__`, which has no number.

## Parameters are read with inspect.signature()

`run_func_with_dict()` reads the parameters of every `main()` and `app_map()` with `inspect.signature()`,
whatever it is: a function, a decorated function, a method, a partial, or an object that can be called.

-   **There is no faster reader for plain functions.** One that read the parameters from the function
    itself saved 25 to 35 microseconds a request on Linux, and 75 to 90 on Windows. It was a second way to
    do one thing, with a rule of its own for when it applied.
-   **No annotation is run.** Since Python 3.14, `inspect.signature()` runs an annotation unless it is
    asked for the annotations as text, and fails on one that names a type which only a type checker
    imports. `signature_options` asks for text.
-   **`signature_options` is one expression.** The module that names the format is not there before Python
    3.14, and an `if` around an import would leave a line that does not run on one Python or the other. CI
    asks for every line to run on each Python that it tests with.

## What is not asked of Werkzeug

Werkzeug warns about a function for a release or more before it takes the function away. Its development
branch for 3.2, as it stood in December 2026, marks three that Cylinder called for removal in 4.0. Each did
little, so Cylinder does it itself, in a way that is the same on every Werkzeug:

-   **The path of the URL is read from the WSGI environment**, and not with `get_path_info()`. Werkzeug
    names `request.path` in its place, where the slashes at the start are merged into one, and `//users` is
    not the URL of `/users`.
-   **Cylinder has its own list of the headers that an error does not carry over**, in
    `headers_left_behind`, and not `is_entity_header()`, which knows four of them on that branch. A header
    is on the list if it says something about the body that is thrown away, or what to do with it, which
    Werkzeug's list did not cover: without `Content-Disposition`, an error was saved as the download that
    it took the place of.
-   **The `ETag` of a file is set as a header**, in the quotes that it is sent in, and not with
    `Response.set_etag()`.

**`static_file()` still calls `Response.make_conditional()`**, which the same branch marks for removal in
3.3. The two methods that take its place are in no Werkzeug before 3.2, so the call stays until the oldest
Werkzeug that Cylinder allows has them.

**`If-Match` is answered by `static_file()`, and kept from `make_conditional()`.** Werkzeug sends the file
with the `412`, takes `*` for a tag that no file has, and does not look at the header for a range that it
can serve, which is the case that the header is sent for. `If-Unmodified-Since` is answered beside it,
where the HTTP standard puts it: Werkzeug reads its date and does nothing with it.

**Cylinder allows no Werkzeug that its tests have not run on.** A release of Cylinder cannot be changed
once it is published, and on the Werkzeug that takes `make_conditional()` away, `static_file()` would
answer a `500` for every file. The bound is raised in a release of Cylinder with a new minor number, as
[the reference](reference.md#what-is-promised) promises, once the tests pass on the new Werkzeug: the
[contributing guide](general/contributing.md#what-ci-does) says how a new one is noticed.

## Logging

-   **A record is written by the thread that logs it.** Handing each record to a thread of its own was
    tried, and cost more than writing it. [A slow log handler](operations.md#a-slow-log-handler) shows what
    to do for a handler that waits.
-   **A log handler keeps a formatter of its own**, and one that has none is given Cylinder's. One place to
    set the format is the handler's own, and a handler that came with a format, as pytest's `caplog` does,
    keeps it.
-   **The URL and the method of a request are logged in ASCII**, with everything else percent-encoded, and
    not as `request.url`. That raises for a `Host` that Werkzeug cannot make a URL of, such as
    `[::1.2.3.999]`, which any client can send. A decoded URL or method also holds whatever characters a
    client chose, which a log file may not be able to hold, and which a terminal may act on.
-   **The request fields are added on the handler as well as on the logger.** A record from a logger
    beneath the app's own, as `logger.getChild()` makes one, reaches the handler without passing through a
    filter of the app's logger.
-   **A request ID is random.** It is not taken from the clock, because requests in other threads and
    worker processes can start in the same instant, and each needs an ID of its own.
-   **Times are measured with `time.perf_counter()`.** The system clock can be set while a request runs.
    `time.monotonic()` cannot, but before Python 3.13 it moves in steps of about 16 milliseconds on
    Windows.

## The cylinder command

[The command](cli.md) is `src/cylinder_cli.py`, a second module in the same package, with what it says of
the code of any file in `src/cylinder_lint.py`. The framework never imports either.

-   **It reads the script, and does not import it.** A reference such as `cylinder_main:app` has to be
    imported, and importing an app runs it: the chat example creates its database as it is imported, and
    opens a connection in `app_map()`. The command parses the script instead, and takes from the syntax of
    `app_map()` and `get_app()` what is written out there: the directory and the name of the webapp, the
    keys of the extras, and those of `abort_extra`. So it can promise that it changes nothing, and still
    know the extras and the statuses for certain. What only running the script would tell, such as a webapp
    from a table of hostnames, makes it ask for the path of the webapp, with `--extras`.
-   **A handler file is parsed, and never run.** Its source is compiled, as `get_code()` compiles it, and
    read as a syntax tree. Running the top of a file to look at its `main()` would run the app's imports.
-   **The files of a request are found by the framework's own functions.** The command sets `request_state`
    as `respond()` does and calls `find_levels()`, `get_processors()`, `turn_down()`, and `find_files()`. A
    copy of their rules would drift: the first sketch of the command worked out the `404` and the `405` by
    itself, and got a URL with a slash at its end wrong. A test sends each of a list of requests to a real
    app and compares the files that ran with what the command says.
-   **So it is in the same package.** Those functions are not promised, and can change in any release. In
    the package, the command is always the one that was tested with the framework beside it, and it answers
    by the rules of the Cylinder that serves the app.
-   **Those names are now used twice.** `cylinder_cli.py` uses `request_state`, `find_levels`,
    `get_processors`, `turn_down`, `find_files`, `get_url_segments`, `load_directory`, `handler_suffix`,
    `handler_source`, `redirects`, and `__version__`. A change to one of them is a change to the command,
    and its tests fail if they stop agreeing. It also lists the parameters that Cylinder passes, which a
    test checks against what a server says is available.
-   **An error is what is sure to be one.** A finding is an error only where the source leaves no doubt,
    and where it could be meant it is a warning or nothing: a `main()` that ends in a call is not said to
    return `None`, since the call may be `abort()`. A read of the body is looked for only where a plain
    `main()` asks for `request`: in any other file the name is something of the file's own. A placeholder
    that a file asks for is an error only where the file is sure to run for a URL above it. A status that
    only `abort_extra` can give a class is an error only where the script says what `abort_extra` holds. A
    check that cries wolf is switched off.
-   **A warning may steer, and not only warn.** Some warnings are of what does no harm yet, such as a
    module among the pages that no file server sends, or a class at the top of a handler file. Each is a
    rule that the guide gives, and a person or an assistant who runs the command learns the layout from it.
-   **Code that is never reached is taken out first.** `read_source()` drops what comes after a `return` or
    an `abort()` before any check reads the file, and one warning says where it was. A mistake there is in
    no request, and each check would otherwise have to know that.
-   **It has a few of a linter's checks, and runs no linter.** An assistant writes names that do not exist,
    each a `500` that the command said nothing of. The checks need only the standard library, where a
    linter would be a second dependency of the framework, with rules and output that change under the codes
    that Cylinder promises. They know what a linter cannot: what `request`, `response`, and `cylinder`
    have, that `abort()` raises, and which values a client sends. What a Go compiler refuses and what
    Pylint reports were the measure of what else to add, without the rules of style.
-   **It imports a few modules of Python to look names up in.** A list of their names would be out of date
    with the next Python. They are the ones in `MODULES`, and none is of the app. Those whose names differ
    between systems, such as `os` and `socket`, are left out, so that Windows and Linux report the same.
-   **The app's own modules are read, and not imported.** Handlers are kept thin, so most of an app is in
    its modules, and a name that a handler and a module do not agree on is a `500` for one URL alone.
    `Modules` finds a module as Python does, from the directory of the script, and `module_of()` makes a
    stand-in for it from its source: a module with the same names, and functions with the same parameters.
    So a name is looked up there as it is in a module of Python. Only modules that something imports are
    read, which leaves out the tests and a virtual environment beside the script. Where the source does not
    tell every name, as with `globals()`, the stand-in has any. A name that a file sets in a module, as
    `store.db = connect()`, is there for the files read after it, and the script is read first.
-   **A test of what a client sends is trusted, and not followed.** `number` and `injection` say nothing of
    a function that tests a value in a way they know, or of a placeholder that an early hook asks for.
    Whether the test is a good one is for a person to say.
-   **It stops where a type checker starts.** Types are followed no further than one expression. A name
    counts as defined if anything in the file could define it, in any scope. That misses a variable that is
    read before it is set, and in the 2,700 files of the packages that Cylinder is developed with it
    reported no name that Ruff does not. A module that is not installed is not reported, since pre-commit
    runs the command where the app's packages are not. An attribute that an app sets on `request` itself is
    reported wherever it is used. Where it is set is not followed, so the command could not tell it from a
    misspelling, and an extra is the place for such a value.
-   **Headers are left to a scanner.** Whether a response has its security headers is only known from a
    response, and sending requests is what the command promises not to do.

## What the code is held to

-   **The tests of the framework call `get_app()` and `get_asgi_app()`, and nothing else in the module.**
    Everything inside can be rearranged without touching a test of it, and a change that a client could see
    fails one. Every test of `get_app()` runs against `get_asgi_app()` as well, and `tests/uvicorn_test.py`
    runs the ASGI app under a real Uvicorn.
-   **CI runs on Linux, Windows, and macOS**, because what a name matches is decided by the filesystem.
-   **A warning fails a test.** `pytest.ini` turns every warning into an error. So a call that Werkzeug or
    Python has marked for removal fails a test while it still works for a user. The job for Windows and
    macOS installs the newest Werkzeug each time it runs, and is where such a call fails first.
-   **Complexity has upper limits.** Ruff holds each function to a McCabe complexity of 15, 20 branches, 70
    statements, 8 arguments, and 5 nested blocks, and complexipy to a cognitive complexity of 25.
    `tests/complexity_test.py` holds each file in `src` to 1,000 executable lines.

The [contributing guide](general/contributing.md) has the rest.

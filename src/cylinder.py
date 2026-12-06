"""
Cylinder is a small web framework for WSGI and ASGI, built on werkzeug, in which the filesystem is the
routing table: a URL is handled by the file whose path matches it.

This file is the whole framework. Its comments say what the code does. Where the reason for it is longer
than a comment should be, it is in the design notes: https://plasmacan.github.io/cylinder/design/
"""

import asyncio
import contextlib
import contextvars
import importlib.util
import inspect
import io
import logging
import mimetypes
import os
import re
import secrets
import sys
import threading
import time
import urllib.parse
from datetime import datetime
from types import SimpleNamespace
import traceback
from collections import deque, namedtuple
from collections.abc import AsyncIterable, Iterable
from concurrent.futures import ThreadPoolExecutor
from wsgiref.util import is_hop_by_hop

import werkzeug.exceptions
import werkzeug.test
import werkzeug.urls
import werkzeug.wrappers

# Copyright 2026, The Plasma Foundation Inc. Licensed under the Apache License 2.0.
__version__ = "1.2.0"
# the names that the reference promises: every other name in this file can change in any release
__all__ = ["get_app", "get_asgi_app", "static_file"]


# What is known of the request that is being answered, in the context that it runs in: its ID, the levels
# that find_levels() found, and the segments of its URL. See respond().
request_state = contextvars.ContextVar("request_state")
# the compiled code of each handler file used so far, as {path: (version, spec, code)}; see get_code()
handler_code = {}
# what follows the name in the filename of a page handler, a hook or an error handler
handler_suffix = re.compile(r"\.(?:(?:page|tree)\.[^.]+|hook\.(?:early|late)|\d+)\.py$")
# The name of a file that may hold the code of one: what says the kind of a handler file, in any letter
# case, with a ".py" anywhere after it. So it is in admin.hook.early.py~ and admin.hook.early - Copy.py,
# two copies of a hook.
handler_source = re.compile(r"\.(?:(?:page|tree)\.|hook\.(?:early|late)|\d+\b).*\.py", re.IGNORECASE)
# the filename of a page handler, as (name, kind, method): a method is put into it in lowercase letters
page_file = re.compile(r"(.+)\.(page|tree)\.([a-z]+)\.py")
# what is in a directory: see list_directory(), which makes one
Listing = namedtuple("Listing", "kinds names placeholders pages")
# every directory read so far, as {directory: (version, listing)}; see load_directory()
directory_listings = {}
# the listing of a directory that has nothing in it, or that is not there
nothing_listed = Listing({}, frozenset(), (), {})
# Since python 3.14, inspect.signature() runs the annotations of a function unless it is asked for them
# as text, and fails on one that names a type which only a type checker imports. The module that names
# the format is not there before 3.14.
signature_options = (
    {"annotation_format": importlib.import_module("annotationlib").Format.STRING}
    if sys.version_info >= (3, 14)
    else {}
)
# The file types that python knows, and nothing that the machine adds to them. The functions of mimetypes
# add what the windows registry says, where a program can have named .mjs text/plain.
mime_types = mimetypes.MimeTypes()
# On windows, the bit that is set in the tag of every reparse point that stands for another path, as a
# symbolic link and a junction do. Microsoft calls such a tag a name surrogate.
name_surrogate_bit = 0x20000000
# The headers of a response that are not carried over to the response that takes its place: see
# replace_response(). Each says something about the body, which is thrown away, or what to do with it.
# The first ten are the ones that HTTP once called entity headers. A Location belongs to the redirect or
# the "201 Created" that it was set for. An ETag and an Accept-Ranges belong to the body they were sent
# with: on an error, a browser could store the error page under the ETag of the file, and later be told
# that the page is still current. With a Content-Disposition a browser saves the error page as a file,
# under the name of the download. A client checks the body against a digest. And the last two tell a
# proxy to send a file in place of the body, which would be the file that was just refused.
headers_left_behind = frozenset(
    "allow content-encoding content-language content-length content-location content-md5 content-range "
    "content-type expires last-modified location etag accept-ranges content-disposition content-digest "
    "repr-digest digest x-accel-redirect x-sendfile".split()
)

# What HTTP allows in the head of a response (RFC 9110): see unsendable_line(). The status is that of a final
# response: three digits from 200 to 599, a space, and the reason. The name of a header is a token. Its value,
# like the reason, has no control character but the tab, and ends at the last character of latin-1, in which a
# server writes it. A Content-Length is one number, with the spaces and tabs that HTTP allows around a value.
status_line = re.compile(r"[2-5][0-9]{2} [\t\x20-\x7e\x80-\xff]*")
header_name = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
header_value = re.compile(r"[\t\x20-\x7e\x80-\xff]*")
content_length = re.compile(r"[\t ]*[0-9]+[\t ]*")

# The most of a body that the ASGI app receives for an async page, where request.max_content_length is not set:
# see get_asgi_app(). The body is held in memory, also for a page that never reads it, so without a limit a
# client could fill the memory.
async_body_limit = 16 * 2**20

# The format of a log handler that has no formatter of its own: see configure_logging().
log_formatter = logging.Formatter(
    "%(levelname)s %(timestamp)s %(filename)s:%(lineno)s %(request_id)s\n    %(message)s\n"
)
# the logger that every app logs through, which configure_logging() sets up when an app is made
logger = logging.getLogger("cylinder")


def get_app(
    app_map,
    *,
    log_level=logging.DEBUG,
    log_handler=None,
    request_id_header=None,
    abort_extra=None,
):
    """Return the WSGI application, which asks app_map() for the webapp that answers each request.

    app_map() is passed the parameters that it names, and returns (site_dir, site_name) or (site_dir,
    site_name, extras). The options after it are passed by name. The reference says what each one does, and
    what a handler is passed: https://plasmacan.github.io/cylinder/reference/
    """
    respond = get_responder(app_map, log_level, log_handler, request_id_header, abort_extra)

    def app(environ, start_response):
        async def start(status, headers, exc_info=None):
            start_response(status, headers, exc_info)

        # The code of the webapp runs in the server's thread, as it is called. A coroutine runs to the end in
        # an event loop of the request's own, which the runner makes when it is first given one, so a request
        # whose code is all sync makes none. The loop is closed once the request has been answered. (Used in
        # a with statement, a runner makes its loop at the start.) Given a factory, the runner does not set its
        # loop as the thread's, and so does not unset the one that was there when it closes.
        runner = asyncio.Runner(loop_factory=asyncio.new_event_loop)

        async def call(func, *args):
            returned = call_sync_code(func, *args)
            if not inspect.iscoroutine(returned):
                return returned
            context, raised = contextvars.copy_context(), []
            # The runner is given a coroutine that puts what this one raises in raised: see catch_into(). Either
            # one that the runner cannot run, as inside another event loop, is closed, so that it is not reported
            # as never awaited.
            caught = catch_into(returned, raised)
            try:
                with contextlib.closing(returned), contextlib.closing(caught):
                    result = runner.run(caught, context=context)
            finally:
                keep_context(context)
            if raised:
                raise raised.pop()
            return result

        try:
            request = werkzeug.wrappers.Request(environ, shallow=True)
            _, body = run_in_one_step(respond(request, start, call))
        finally:
            runner.close()
        return body

    app.logger = logger
    app.test_client = lambda: werkzeug.test.Client(app)
    return app


def get_asgi_app(
    app_map,
    *,
    log_level=logging.DEBUG,
    log_handler=None,
    request_id_header=None,
    abort_extra=None,
):
    """Return the ASGI application: the one that get_app() returns, for an ASGI server.

    It answers each request as that one does, and takes the same parameters. Here a sync function of the
    webapp runs on a thread of the request's own, so that it cannot hold up the event loop, and a coroutine
    that it returns, as an async def main() does, is awaited on the event loop. All of a request runs in one
    context of its own: see run_in_thread().
    """
    respond = get_responder(app_map, log_level, log_handler, request_id_header, abort_extra)

    async def app(scope, receive, send):
        if scope["type"] != "http":
            await answer_other_than_http(scope, receive, send)
            return
        context = contextvars.copy_context()
        stop = await asyncio.create_task(answer(scope, receive, send, context), context=context)
        if stop is not None:
            raise stop

    async def answer(scope, receive, send, context):
        """Answer an HTTP request, in a task that runs in context, with a thread of its own for its sync code.

        Return the SystemExit or KeyboardInterrupt that the code of the webapp raised, if it raised one, for
        app() to raise to the server.
        """
        # One thread runs all of the sync code of the request, one call after another, as a WSGI server's thread
        # does. So an object that works only on the thread that made it, such as a sqlite3 connection that
        # app_map() opens, works in the page, its streamed body, and the cleanup. In a pool that the requests
        # shared, each call was given whichever thread was free.
        thread = ThreadPoolExecutor(max_workers=1)
        body = ReceivedBody(receive)
        request = werkzeug.wrappers.Request(environ_of(scope, body), shallow=True)
        is_there = True

        async def send_to_client(message):
            # The ASGI spec has a server raise an OSError from send() once the client has gone. The request
            # has been answered then, and there is no one to tell. So this returns False, and then nothing
            # more is sent or made, and the body is closed, as when receive() says that the client has gone.
            # Raised, it was an error in the server's log.
            nonlocal is_there
            try:
                await send(message)
            except OSError:
                is_there = False
            return is_there

        async def start(status, headers, exc_info=None):
            # ASGI sends a status without its reason, and the names of headers in lowercase. HTTP reads the
            # spaces and tabs around a value as no part of it, and h11, which Hypercorn uses, and Uvicorn
            # where httptools is not installed, refuses a value that has them.
            code = int(status.split()[0])
            headers = [
                (name.lower().encode("latin1"), value.strip(" \t").encode("latin1"))
                for name, value in headers
            ]
            await send_to_client({"type": "http.response.start", "status": code, "headers": headers})

        async def call(func, *args):
            returned = await run_in_thread(thread, context, func, *args)
            if not inspect.iscoroutine(returned):
                return returned
            # A coroutine runs on the event loop, where reading the body cannot wait for it to arrive. One that
            # is given a request that it can read, as a page handler is, is given one that has arrived in full,
            # up to request.max_content_length, which Werkzeug holds a sync one to, or async_body_limit where
            # that is not set. It is closed if it never runs, as when the client has gone, so that it is not
            # reported as never awaited.
            with contextlib.closing(returned):
                if not request.shallow:
                    limit = request.max_content_length
                    await body.receive_all(
                        async_body_limit if limit is None else limit, request.content_length
                    )
                return await await_async_code(returned)

        try:
            response, chunks = await respond(request, start, call)
            try:
                if is_there:
                    await send_body(request, response, chunks, send_to_client, body, thread, context)
            finally:
                # ASGI has no step in which the server closes the response, so what was registered with
                # call_on_close() runs once the body has been sent. A body that has no close(), as a list that
                # direct_passthrough hands on as it is, has nothing to run (PEP 3333).
                close = getattr(chunks, "close", None)
                if close:
                    await run_in_thread(thread, context, close)
        except (SystemExit, KeyboardInterrupt) as stop:
            # Raised from a task, either one is raised by asyncio out of the event loop, past the server, which
            # catches what its app raises and goes on: the loop stopped, and the server with it, with every
            # request in progress. Returned, it is raised by app(), in the server's own task.
            return stop
        finally:
            # Nothing is left for the thread to run: each call was awaited until it was done. It ends at once,
            # without the event loop waiting for it.
            thread.shutdown(wait=False)

    app.logger = logger
    return app


async def answer_other_than_http(scope, receive, send):
    """Answer an ASGI connection that is not an HTTP request: the lifespan of the server, or a WebSocket."""
    if scope["type"] == "lifespan":
        # Told that the server starts and then that it stops, the app has nothing to do at either. One that
        # does not answer is logged as not taking part, at each start, and Uvicorn started with --lifespan on
        # refuses to start.
        while (await receive())["type"] == "lifespan.startup":
            await send({"type": "lifespan.startup.complete"})
        await send({"type": "lifespan.shutdown.complete"})
        return
    if scope["type"] == "websocket":
        # A WebSocket belongs to an async framework that a Cylinder app is mounted in. Closed before it is
        # accepted, it is refused with a 403. Raised, it was an error with a traceback in the server's log, for
        # a request that any client can send.
        await send({"type": "websocket.close"})
        return
    raise ValueError(f"Cylinder answers HTTP requests, and not {scope['type']!r}")


def get_responder(app_map, log_level, log_handler, request_id_header, abort_extra):
    """Return respond(), which get_app() and get_asgi_app() each wrap for the protocol of a server."""
    if not callable(app_map):
        raise ValueError("app_map must be a function")

    configure_logging(log_level, log_handler or logging.StreamHandler(sys.stderr))
    aborter = werkzeug.exceptions.Aborter(extra=redirects | (abort_extra or {}))

    def abort(status, *args, **kwargs):
        # a redirect is given its URL, and anything else its description: see abort_with_description()
        if status in redirects:
            aborter(status, *args, **kwargs)
        abort_with_description(aborter, status, *args, **kwargs)

    async def respond(request, start_response, call):
        """Answer a request, and return (response, body): what was given to the server, and its body.

        start_response is awaited where a WSGI app calls it. call(func, *args) is awaited to run code of the
        webapp: it calls func, which calls that code, and awaits a coroutine that it returns. get_app() and
        get_asgi_app() each say where that code runs.
        """
        environ = request.environ
        # perf_counter() only goes forward, where the system clock can be set while a request runs
        start_time = time.perf_counter()
        # Random, not taken from the clock: requests in other threads and worker processes can start in
        # the same instant, and each needs an ID of its own.
        request_id = request.headers.get(request_id_header) or f"req_{secrets.randbits(52):013X}"
        # no handler file can be found until app_map() has chosen a site; see find_levels()
        request_state.set(SimpleNamespace(request_id=request_id, levels=[]))
        params = {"request": request, "abort": abort, "logger": logger, "request_id": request_id}
        request_line = (
            request.remote_addr,
            # A client can put any characters in the method, and a development server passes them on. They
            # are percent-encoded as logged_url() encodes a URL, all but the ones that HTTP allows in it.
            urllib.parse.quote(request.method, safe="!#$&'*+^`|"),
            logged_url(request),
            environ.get("SERVER_PROTOCOL", ""),
        )
        logger.debug("INCOMING_REQUEST: %s %s %s %s", *request_line)

        # The response of the request is the one in params, and nothing else keeps it: each file is passed it
        # from there, and the response of an error takes its place there. See replace_response().
        params["response"] = werkzeug.wrappers.Response()
        # set when the server is given the response: see the except below
        is_started = False
        # set once the server has taken a response, this one or the 500 in its place: see the finally below
        is_answered = False
        try:
            await run_files(app_map, request, params, call)

            # What the server is given is made here, and not by calling the response, so that a response
            # that cannot be sent fails here: werkzeug reads a Location as a URL when it writes the
            # headers, and refuses one that is not.
            body, status, headers = params["response"].get_wsgi_response(environ)
            line = unsendable_line(status, headers)
            if line is not None:
                raise ValueError(f"a response cannot be sent with this line in its head: {line!r}")
            # A server can check the headers by rules of its own when it is given them, and raise for one that
            # it refuses.
            is_started = True
            await start_response(status, headers)
            is_answered = True

        except Exception as error:
            # Not even handle_error() could answer, as when the headers of the response cannot be read, or
            # the server refused them. Nothing of the response is kept but what it was told to do when it
            # is closed.
            logger.error("".join(traceback.format_exception(error)))
            response = werkzeug.exceptions.InternalServerError().get_response()
            response.call_on_close(params["response"].close)
            params["response"] = response
            body, status, headers = response.get_wsgi_response(environ)
            # A server that has refused a response takes another only with the exception that it raised
            # (PEP 3333). One that was given none is not given it: werkzeug's test client raises it.
            await start_response(status, headers, sys.exc_info() if is_started else None)
            is_answered = True

        finally:
            # params holds the exception, and its frames hold params. Emptied, it lets go at once of what
            # a failing handler held, such as a connection from a pool: the garbage collector is slower.
            response = params["response"]
            params.clear()
            ms = round((time.perf_counter() - start_time) * 1000)
            status = response.status if is_answered else "no response"
            logger.info("%s %s %s %s | %s | request completed in %s ms", *request_line, status, ms)
            if not is_answered:
                # Raised, as where the server cancels the request or a handler calls sys.exit(), respond() gives
                # no server a response, which it would close once it had sent it. So the latest is closed here,
                # which closes the ones that it took the place of: what call_on_close() registered still runs.
                await call(response.close)

        return response, body

    logger.debug("Plasma cylinder energized. Awaiting requests.")

    return respond


async def run_files(app_map, request, params, call):
    """Run app_map(), the hooks and the page on the response in params, and any error handler.

    An exception that any of them raises is answered here, by handle_error(), with a response that takes
    the place of that one. respond() gives the server the response that params has in the end.
    """
    try:
        site_dir, site_name, extras = unpack_app_map(
            await call(run_func_with_dict, params, app_map, "app_map()")
        )
        # there is no exception yet; set here so that handlers can always ask for "e"
        params["e"] = None

        # The path as the server passed it: in request.path, werkzeug has already merged the slashes at
        # the start into one. A server passes the bytes of a path as latin-1 text, and they are read as
        # werkzeug reads them for request.path, where a byte that is not UTF-8 becomes U+FFFD.
        url_path = request.environ.get("PATH_INFO", "").encode("latin1").decode(errors="replace")
        segments = request_state.get().segments = get_url_segments(url_path)
        # nothing in the URL is accounted for until get_processors() matches a page handler
        params["remainder"] = list(segments)
        # Cylinder's own parameters are all in params by now, so that an extra cannot take the name of
        # one. The extras follow, so that a placeholder cannot take the name of either.
        add_extras(params, extras)
        find_levels(site_dir, site_name, segments, params)

        # A URL is served in one spelling only: the one that get_url_segments() had nothing to leave out
        # of. The slash at the start is not compared, because a server may pass the root of the site as an
        # empty path.
        is_canonical = url_path.removeprefix("/") == "/".join(segments)
        early_hooks, page, methods = get_processors(request.method, is_canonical, params)
        for early_hook in early_hooks:
            await process_module(early_hook, params, call)
        if not page:
            turn_down(params["abort"], methods, is_canonical)
        await process_module(page, params, call, shallow_request=False)
    except Exception as error:
        await handle_error(error, params, call)

    # The late hooks of every level that was found, from the URL back up. They are looked for here, so
    # that they also run for an error that was raised before the last level was found.
    for late_hook in find_files("hook.late"):
        try:
            await process_module(late_hook, params, call)
        except Exception as error:
            # A late hook that fails is answered with its own error, and is not run a second time. The
            # late hooks above it still run, on that error.
            await handle_error(error, params, call)


def run_in_one_step(coroutine):
    """Return what a coroutine returns that never waits for anything, running it without an event loop.

    Under WSGI, respond() is such a coroutine: nothing that it awaits there waits, as get_app() says. So it
    ends in its first step, and does so here, in the server's thread and in its context, where what it sets
    in request_state is still set while the server sends the body and closes it.
    """
    try:
        coroutine.send(None)
    except StopIteration as finished:
        return finished.value
    raise AssertionError("respond() waited for something under WSGI")


def keep_context(context):
    """Set each context variable to its value in context, a copy of the current context that code ran in.

    Under WSGI a coroutine runs in a copy: the runner cannot run it in the context of the server's thread,
    which that thread is in. So what one file sets in a ContextVar is seen by the files after it, as it is
    where they all run in one thread. A token that var.set() returns there can be reset only in the copy.
    """
    for var, value in context.items():
        var.set(value)


async def catch_into(coroutine, raised):
    """Return what a coroutine returns, or put the exception that it raises in the list raised and return None.

    Under get_app() a runner makes a task for a coroutine. A task keeps what its coroutine raises, and the
    frames of the event loop that runs the task keep the task. They are among the frames that the exception
    keeps, so only the garbage collector let go of the three, and of what a failing handler held, such as a
    connection from a pool. In a list that call() takes it out of to raise it, nothing keeps it once it has
    been answered.
    """
    try:
        return await await_async_code(coroutine)
    except Exception as error:
        raised.append(error)


class ThreadDone(asyncio.Future):
    """What a task awaits while code runs in the task's context on the request's thread: see run_in_thread().

    It cannot be cancelled. A task that is cancelled while it waits for one is woken once it is done, and the
    cancellation is raised then, in place of what the code returned. A coroutine that it returned, as the
    file of an async def main() does, is closed, so that it is not reported as never awaited.
    """

    def cancel(self, msg=None):
        # Called when the task is cancelled, which can be after the code is done: a future that is done still
        # runs a callback that is added to it. The callback is taken off before it is added, so that there is
        # one however often the task is cancelled. A cancel scope of anyio cancels a task again on every pass of
        # the event loop until the task has ended, and each time added one more.
        self.remove_done_callback(close_returned_coroutine)
        self.add_done_callback(close_returned_coroutine)
        return False


def close_returned_coroutine(future):
    """Close the coroutine that a future holds as its result, if it holds one. A done callback."""
    if future.exception() is None and inspect.iscoroutine(future.result()):
        future.result().close()


def run_in_thread(thread, context, func, *args):
    """Return a ThreadDone for func(*args), which runs on the request's thread in context, the awaiting task's.

    Under ASGI, all of a request runs in one context: the task that answers it, and its code on its thread. So
    what one file sets in a ContextVar is seen by the files after it, and a token that var.set() returns in
    one can be reset in another, as where they all run in one thread. A context can be entered by one thread
    at a time, so the task and the thread take turns. The work starts once the task has stopped to wait for
    it, and the task is not woken before the work is done, not even to be cancelled. Started at once, the
    work could find the task still in the context; woken early, the task could not enter it, and was never
    woken again.

    It is not a coroutine, so that no frame holds the future while the task awaits it. The future holds what
    func raised, whose traceback holds the frame that raises it again: until the garbage collector ran, a
    handler that failed kept what it held, such as a connection from a pool.
    """
    loop = asyncio.get_running_loop()
    done = ThreadDone(loop=loop)

    # The task cannot be cancelled until done is, so done is given whatever the work comes to, or the task
    # waited for ever: below, a thread that cannot be started, as where the system has no more to give.
    # Nothing is raised here: the frame would be in the traceback, and hold it.
    def finish(running):
        if running.exception() is None:
            done.set_result(running.result())
        else:
            done.set_exception(running.exception())

    def start():
        try:
            work = loop.run_in_executor(thread, context.run, call_sync_code, func, *args)
            work.add_done_callback(finish)
        except Exception as error:
            done.set_exception(error)

    loop.call_soon(start)
    return done


def call_sync_code(func, *args):
    """Return func(*args), raising a RuntimeError in place of a StopIteration or a CancelledError that it raises.

    Sync code of the webapp is called through this, under either app. A future cannot hold a StopIteration, which
    next() raises for a generator that finds nothing. Before python 3.13 the future that asyncio makes for the work
    of a thread refused one and was never done, so the request waited for ever for code that had ended. Python
    makes the same RuntimeError of one that a coroutine raises (PEP 479). A CancelledError, which asyncio.run()
    raises for a coroutine that awaits what was cancelled, is not an Exception, so nothing answered it: see
    await_async_code(). On the request's thread, it also ended the task that waits for the thread, as if the server
    had cancelled the request.
    """
    try:
        return func(*args)
    except (StopIteration, asyncio.CancelledError) as error:
        raise RuntimeError(f"sync code raised {type(error).__name__}") from error


async def await_async_code(coroutine):
    """Return what a coroutine returns, raising a RuntimeError in place of a CancelledError that cancels nothing.

    Async code of the webapp is awaited through this, under either app. It raises a CancelledError when it awaits
    what was cancelled: a task that it cancelled itself, or a future that a library cancelled when its connection
    broke. That is not an Exception, so nothing answered it, and it went to the server, past the 500 handler and
    the late hooks. Where the task that awaits the code has been cancelled, it is the cancellation, and is raised
    as it is: an ASGI server cancels the task of a request, and for Ctrl+C python cancels the task that the runner
    of get_app() made.
    """
    try:
        return await coroutine
    except asyncio.CancelledError as error:
        if asyncio.current_task().cancelling():
            raise
        raise RuntimeError("async code raised a CancelledError that cancelled nothing") from error


async def send_body(request, response, body, send, received, thread, context):
    """Send the body of a response to an ASGI server, a chunk at a time.

    A body that is in memory is sent from the event loop. Any other is made by code of the webapp, such as a
    generator that reads a file, and each of its chunks is made on thread and in context, the request's own,
    while the event loop watches for the client to leave: see watch_for_disconnect() of
    ReceivedBody. send() returns False where the server says so by raising from it: see get_asgi_app(). No
    more of a body is asked for or sent once the client has gone, or has all of it. Then its end is sent at
    once, before a client that has it all can close the connection: at its Content-Length, where PEP 3333 asks
    a WSGI server to stop, and at the start where HTTP has no body.
    """
    # an interim status, which has no body either, is never sent: see unsendable_line()
    has_body = request.method != "HEAD" and response.status_code not in (204, 304)
    length, sent = response.content_length if has_body else 0, 0
    # a WSGI body is any iterable, such as a list that direct_passthrough hands on as it is
    chunks = iter(body)
    # What next() returns at the end of the body. It is no value that a body can hold: where it was None, a
    # generator that yielded None ended the body there, and the client was sent part of it with a 200.
    end = object()
    gone = None if response.is_sequence else received.watch_for_disconnect()
    try:
        while length is None or sent < length:
            if gone and gone.done():
                # nothing more is sent to a client that has gone; a watch that failed raises here
                return gone.result()
            chunk = (
                next(chunks, end)
                if gone is None
                else await run_in_thread(thread, context, next, chunks, end)
            )
            if chunk is end:
                break
            if length is not None:
                # A WSGI server cuts the chunk that goes past the Content-Length (PEP 3333). Uvicorn raises from
                # send() before writing any of it, and the client was left with less of the body than it was told.
                chunk = chunk[: length - sent]
            sent += len(chunk)
            if not await send({"type": "http.response.body", "body": chunk, "more_body": True}):
                return
        await send({"type": "http.response.body", "body": b"", "more_body": False})
    finally:
        if gone:
            gone.cancel()


class ReceivedBody(io.RawIOBase):
    """The body of an ASGI request, as the file that werkzeug reads a body from.

    Code on the request's thread reads the body as it arrives: a read that finds nothing left waits while the
    event loop receives the next part. Code on the event loop cannot wait for it, so it reads only what
    receive_all() received before it ran. Once a streamed response is being sent, nothing more can be read.
    """

    def __init__(self, receive):
        super().__init__()
        self.receive = receive
        self.loop, self.loop_thread = asyncio.get_running_loop(), threading.get_ident()
        # what has arrived and has not been read, in the parts that it arrived in
        self.parts = deque()
        self.more_body = True
        self.is_watched = False

    def readable(self):
        return True

    def readinto(self, buffer):
        while not self.parts and self.more_body:
            if threading.get_ident() == self.loop_thread:
                raise RuntimeError(
                    "async code cannot wait for the body of a request to arrive. Cylinder receives all of it "
                    "before an async page handler runs; app_map(), a hook or an error handler that reads it must "
                    "be sync"
                )
            if self.is_watched:
                raise RuntimeError(
                    "under ASGI, the body of a request cannot be read once its response has started, when "
                    "what is left of it is received only to learn when the client leaves; read it in main()"
                )
            asyncio.run_coroutine_threadsafe(self.receive_part(), self.loop).result()
        if not self.parts:
            return 0
        part = self.parts.popleft()
        size = min(len(buffer), len(part))
        buffer[:size] = part[:size]
        if size < len(part):
            self.parts.appendleft(part[size:])
        return size

    async def receive_part(self):
        """Receive the next part of the body, and return its length."""
        message = await self.receive()
        if message["type"] == "http.disconnect":
            raise werkzeug.exceptions.ClientDisconnected()
        part = message.get("body", b"")
        if part:
            self.parts.append(memoryview(part))
        self.more_body = message.get("more_body", False)
        return len(part)

    async def receive_all(self, max_length, content_length):
        """Receive what is left of the body, for code on the event loop to read.

        Once more than max_length bytes are held, the request is a 413, and no more of the body is received.
        Werkzeug answers a sync page that reads past request.max_content_length so, and here the body is held
        in memory. A body whose Content-Length is past max_length is a 413 before any of it is received, as
        Werkzeug refuses it from the header alone. Then a client that waits for the server to say "100
        Continue", which it does at the first receive(), sends none of it.
        """
        if content_length is not None and content_length > max_length:
            raise werkzeug.exceptions.RequestEntityTooLarge()
        held = sum(len(part) for part in self.parts)
        while self.more_body:
            held += await self.receive_part()
            if held > max_length:
                raise werkzeug.exceptions.RequestEntityTooLarge()

    def watch_for_disconnect(self):
        """Return a task that is done once the client has gone.

        Only receive() says so: Uvicorn takes what is sent to a client that has gone without a word. What
        arrives of the body until then is thrown away, and not kept for code that could read it later. Kept,
        a large body sent with a GET for a static file would fill the memory.
        """
        self.is_watched = True

        async def wait_for_disconnect():
            # what the client sends of the body comes first, and the message that says it has gone last
            while (await self.receive())["type"] != "http.disconnect":
                pass

        return asyncio.create_task(wait_for_disconnect())


def environ_of(scope, body):
    """Return the WSGI environment of an ASGI request, which werkzeug's Request reads it from.

    The bytes of the URL are given in latin-1, as a WSGI server gives them, where ASGI decodes them as
    UTF-8. The server ends the body where the request does, so werkzeug reads it to the end, also when it
    came without a Content-Length.
    """
    root_path, path = scope.get("root_path", ""), scope["path"]
    # The ASGI spec now asks for the root path at the start of the path, which older servers left out.
    if (path + "/").startswith(root_path + "/"):
        path = path[len(root_path) :]
    environ = {
        "REQUEST_METHOD": scope["method"],
        "SCRIPT_NAME": root_path.encode().decode("latin1"),
        "PATH_INFO": path.encode().decode("latin1"),
        "QUERY_STRING": scope["query_string"].decode("latin1"),
        "SERVER_PROTOCOL": f"HTTP/{scope['http_version']}",
        # the rest of what PEP 3333 asks a server for: code may read it, or hand it on to another WSGI app
        "wsgi.version": (1, 0),
        "wsgi.url_scheme": scope.get("scheme", "http"),
        "wsgi.input": body,
        "wsgi.errors": sys.stderr,
        "wsgi.multithread": True,
        "wsgi.multiprocess": True,
        "wsgi.run_once": False,
        "wsgi.input_terminated": True,
    }
    if scope.get("client"):
        environ["REMOTE_ADDR"], environ["REMOTE_PORT"] = scope["client"][0], str(scope["client"][1])
    # PEP 3333 asks for both. ASGI can give no server, or one without a port, as for a unix socket.
    server_name, server_port = scope.get("server") or ("localhost", None)
    default_port = 443 if environ["wsgi.url_scheme"] == "https" else 80
    environ["SERVER_NAME"], environ["SERVER_PORT"] = server_name, str(server_port or default_port)
    for name, raw_value in scope["headers"]:
        key = name.decode("latin1").upper()
        # A name with an underscore is dropped, as WSGI servers drop it. Here it would be the same as the name
        # with a dash, and a client could send X_Real_Ip beside the X-Real-Ip that a proxy replaces.
        if "_" in key:
            continue
        key = key.replace("-", "_")
        key = key if key in ("CONTENT_TYPE", "CONTENT_LENGTH") else f"HTTP_{key}"
        value = raw_value.decode("latin1")
        # A header that comes more than once is joined into one, as a WSGI server joins it. Cookies are
        # joined as a browser sends them in one header.
        if key in environ:
            value = environ[key] + ("; " if key == "HTTP_COOKIE" else ",") + value
        environ[key] = value
    return environ


def unsendable_line(status, headers):
    """Return the first line in the head of a response that cannot be sent, or None if there is none.

    A server writes the status and the headers once it has them, where nothing can answer. Given one that it
    cannot write, as a character that latin-1 does not have, it fails there. Given one that HTTP does not
    allow, one server sends it as it is, and another refuses it: Uvicorn then sends nothing at all. A header
    that only a server may send, which PEP 3333 keeps from an app, is refused by Waitress, and Uvicorn sends
    a Connection but nothing at all for a Transfer-Encoding. Refused here, each is answered with a 500 under
    every server.
    """
    if not status_line.fullmatch(status):
        return status
    for name, value in headers:
        if not header_name.fullmatch(name) or not header_value.fullmatch(value) or is_hop_by_hop(name):
            return f"{name}: {value}"
    lengths = [value for name, value in headers if name.lower() == "content-length"]
    if len(lengths) > 1 or not all(content_length.fullmatch(length) for length in lengths):
        return f"Content-Length: {', '.join(lengths)}"
    return None


def logged_url(request):
    """Return the URL of a request as it is logged: in ASCII, with everything else percent-encoded.

    It is not request.url. That raises for a Host that werkzeug cannot make a URL of, which any client
    can send, and it is decoded, so a client chose characters that a log file may not be able to hold.
    """
    where = urllib.parse.quote(request.host + request.root_path + request.path, safe="!$&'()*+,/:;=@%[]")
    query = urllib.parse.quote(request.query_string, safe="!$&'()*+,/:;=?@%")
    return f"{request.scheme}://{where}" + (f"?{query}" if query else "")


def unpack_app_map(returned):
    """Return (site_dir, site_name, extras) from what app_map() returned, with {} where it gave no extras.

    Anything else is an error that says what app_map() must return, and the types of what it returned.
    Left unchecked, a fourth value was dropped without a word, and a path returned alone, or the None of a
    lookup that found no webapp, failed further on, in an error that had no word of app_map().
    """
    match returned:
        case (str() | os.PathLike() as site_dir, str() | os.PathLike() as name):
            return site_dir, name, {}
        case (str() | os.PathLike() as site_dir, str() | os.PathLike() as name, dict() | None as extras):
            return site_dir, name, extras or {}
    is_sequence = isinstance(returned, (tuple, list))
    got = [type(value).__name__ for value in returned] if is_sequence else type(returned).__name__
    raise ValueError(
        "app_map() must return (site_dir, site_name) or (site_dir, site_name, extras), where the first two "
        f"are a str or a path and extras is a dict; got {got}"
    )


def add_extras(params, extras):
    """Add the extra parameters that app_map() returned to the ones that Cylinder passes itself.

    An extra with the name of one of those is an error, as a placeholder with it is. It took the place of
    the logger or of abort() for every handler, or was dropped without a word.
    """
    for name in extras:
        if name in params:
            raise ValueError(
                f"app_map() returns an extra parameter named {name!r}, which has the name of another "
                "parameter: one that Cylinder passes itself"
            )
    params.update(extras)


def configure_logging(log_level, log_handler):
    """Set up the logger that every app logs through, to write to log_handler at log_level.

    A handler that has a formatter keeps it, and one that has none is given log_formatter. A record is
    written by the thread that logs it, before the call that logs it returns. For a handler that is slow,
    the standard library has QueueHandler, which hands its records to another thread.
    """
    if log_handler.formatter is None:
        log_handler.setFormatter(log_formatter)
    logger.propagate = False
    logger.setLevel(log_level)
    logger.handlers.clear()
    logger.addHandler(log_handler)
    # On the logger for every handler that it writes to, and on the handler for a record that is handed to
    # it from a logger beneath this one, which passes through no filter of this logger.
    logger.addFilter(add_request_fields)
    log_handler.addFilter(add_request_fields)


def add_request_fields(record):
    """Give a log record the fields that log_formatter uses beside the standard ones. A logging filter."""
    state = request_state.get(None)
    # a record logged in a context that has answered no request, as the line that get_app() logs, has no ID
    record.request_id = state.request_id if state else ""
    created = datetime.fromtimestamp(record.created).astimezone()
    record.timestamp = created.isoformat(timespec="microseconds")
    return True


async def handle_error(error, params, call):
    """Answer an exception raised by app_map(), a hook or a handler, with a response in place of the latest.

    Where the error cannot be answered either, as when the 500 handler raises, the answer is werkzeug's
    page for a 500. It takes the place of the response as any error does: the headers that were set are
    kept, what was registered with call_on_close() still runs, and run_files() runs the late hooks on it.
    That goes for what the handler that failed had set up as well, on the response that it was passed.
    """
    try:
        await answer_error(error, params, call)
    except Exception as failure:
        logger.error("".join(traceback.format_exception(failure)))
        replace_response(params, werkzeug.exceptions.InternalServerError(original_exception=failure))


async def answer_error(error, params, call):
    """Answer an exception with its response, and run the error handler file for its status on it, if any."""
    if not isinstance(error, werkzeug.exceptions.HTTPException):
        original, error = error, werkzeug.exceptions.InternalServerError(original_exception=error)
        error.__cause__ = original  # so that a logged traceback shows what was actually raised
    response = replace_response(params, error)
    logger.debug("abort code %s raised.", response.status_code)

    # An exception that brings its own response is sent as it is: no error handler file answers for a
    # redirect, or for what abort(response) raises.
    is_answered = error.response is not None
    is_server_error = response.status_code == 500  # noqa: PLR2004
    if is_server_error:
        # Logged here, and not left to the 500 handler: that handler chooses what a visitor is told, and
        # one that logs nothing, or that cannot be loaded, must not keep what went wrong out of the log.
        logger.error("".join(traceback.format_exception(error)))
    handler = None if is_answered else next(find_files(response.status_code), None)
    try:
        await process_module(handler, params, call)
    except Exception as handler_error:
        is_http_error = isinstance(handler_error, werkzeug.exceptions.HTTPException)
        if is_http_error and not isinstance(handler_error, werkzeug.exceptions.InternalServerError):
            # An error handler that aborts or redirects has the last word. No other error handler runs for
            # it, so that two handlers can never send a request back and forth.
            replace_response(params, handler_error)
        elif is_server_error:
            # The handler that failed is the 500 handler. It is not asked to answer for its own failure,
            # so that whatever it does, such as raising an alert, happens once. handle_error() answers.
            raise
        else:
            # an exception in any other error handler, or an abort(500), is a 500 error like any other one
            await handle_error(handler_error, params, call)


async def process_module(path, params, call, shallow_request=True):
    """Run a hook, a page handler or an error handler on the response in params.

    path is the path of its file, or None where there is no file to run. The file is run here, from its
    first line, and not when it is found. So none of the code of a page runs for a request that an early
    hook turns away, and a file that fails outside main() is answered as one whose main() fails.

    Only a page handler is given a request whose body it can read. In a hook or an error handler the
    request is shallow, and reading the body raises an error unless the code sets request.shallow to
    False first. So nothing is done with the body of a request that has not been let in, unless the code
    that does it says so. It is set again for each file: what one of them allows itself does not carry
    over to the next.
    """
    if not path:
        return
    params["request"].shallow = shallow_request
    # A file is named by its path, here and in run_func_with_dict(). The name of its module can have a
    # number after it: see get_module().
    logger.debug("passing request to %s", path)
    start_time = time.perf_counter()
    # what the file raises is answered by handle_error(), which makes a 500 of an exception that is not HTTP's
    validate_response(params["response"], await call(run_main, path, params))
    ms = round((time.perf_counter() - start_time) * 1000)
    logger.debug("%s completed in %s ms", path, ms)


def run_main(path, params):
    """Return what main() of a handler file returns, once the file has been run from its first line."""
    return run_func_with_dict(params, get_module(path).main, path)


def replace_response(params, error):
    """Put the response of an error in params, in place of the one there, and return it. The error becomes "e".

    It carries over what hooks and handlers had set up on the response that it replaces. The headers and
    cookies set on that one are copied, and its call_on_close() callbacks will run when the new one is
    closed. The headers in headers_left_behind are not copied, and a header that the new one sets itself,
    such as the Location of a redirect, is not overridden. The old one stays in params until the new one
    has all of that, so that it is still the one that is closed if a header cannot be copied.
    """
    params["e"] = error
    old_response, new_response = params["response"], error.get_response()
    # abort(response) raises an exception whose response is the one already in use
    if new_response is old_response:
        return new_response

    not_copied = headers_left_behind | {name.lower() for name, _ in new_response.headers}
    for name, value in old_response.headers:
        # every cookie is copied, beside any that new_response sets itself
        if name.lower() == "set-cookie" or name.lower() not in not_copied:
            new_response.headers.add(name, value)

    new_response.call_on_close(old_response.close)
    params["response"] = new_response
    return new_response


def validate_response(response_in, response_out):
    """Check response_out, which a file returned: it is response_in, which the file was passed, or a body for it.

    The body of response_in is checked too. A server iterates a body with for, and one that only async for
    can read, such as an async generator, failed in the server once the status had gone out, where no error
    handler could answer.
    """
    if isinstance(response_out, (str, bytes)):
        response_in.data = response_out
    elif response_out is not response_in:
        is_response = isinstance(response_out, werkzeug.wrappers.Response)
        got = "a different Response" if is_response else type(response_out).__name__
        raise ValueError(
            f"must return the response passed in, or a str or bytes to use as its body; got {got}"
        )
    body = response_in.response
    if isinstance(body, AsyncIterable) and not isinstance(body, Iterable):
        raise ValueError(
            f"a streamed body is iterated with for, and not with async for; got {type(body).__name__}"
        )


def get_module(path):
    """Return a new module made by running the code of a handler file.

    While its code runs, the module is in sys.modules under its __name__. Code that makes a class often
    looks there for the module of the class: dataclasses does, to read an annotation that is a string.
    The name is taken out again when the code has run, which leaves nothing of a request behind.

    The name is the path of the file, with a number after it while another request is running the same
    file. No request waits for another, and no name is used once and left behind.
    """
    spec, code = get_code(path)
    dynamic_module = importlib.util.module_from_spec(spec)
    name, number = path, 1
    # setdefault() puts the module under the name only if nothing has it, and does both in one step
    while sys.modules.setdefault(name, dynamic_module) is not dynamic_module:
        number += 1
        name = f"{path}#{number}"
    dynamic_module.__name__ = name
    try:
        exec(code, dynamic_module.__dict__)
    finally:
        sys.modules.pop(name, None)
    return dynamic_module


def get_code(path):
    """Return (spec, code) for a handler file: what a module of it is made from, and its compiled code.

    Both are made only when the file has changed, and every request for the file uses the same two. The
    code is still run for every request, so a handler file keeps no state between requests. It is
    compiled from the source, and not taken from python's bytecode cache, which misses some edits.
    """
    stat = os.stat(path)
    version = (stat.st_mtime_ns, stat.st_size)
    cached = handler_code.get(path)
    if not cached or cached[0] != version:
        spec = importlib.util.spec_from_file_location(path, path)
        cached = (version, spec, spec.loader.source_to_code(spec.loader.get_data(path), path))
        if is_settled(stat.st_mtime_ns):
            handler_code[path] = cached
    return cached[1:]


def is_settled(mtime_ns):
    """Return True if a modification time is old enough that the next change is sure to give another one.

    A filesystem stamps a change from a clock that moves in steps: of a few milliseconds on most, and of
    a second or two on some. A second change in the same step leaves the time as it was. So what was read
    from a file or a directory is kept only once its time is more than two seconds old, and until then it
    is read again for every request.
    """
    return time.time_ns() - mtime_ns > 2 * 10**9


def get_processors(http_method, is_canonical, params):
    # HEAD is answered by the GET files unless a head-specific file exists at the same path.
    # werkzeug drops the response body of a HEAD request, so the GET files need no changes.
    methods = ["head", "get"] if http_method == "HEAD" else [http_method.lower()]
    # A method is put into the filename of a page, so it has to be letters only, and "default" already
    # names the page for every other method. No page can be written for a method that is neither. The
    # hooks run for it as they do for any request, and turn_down() then says it is not implemented.
    if http_method == "DEFAULT" or not http_method.isalpha():
        methods = []

    # early hooks run from the site root down to the URL; run_files() finds the late hooks, which run back up
    early_hooks = list(find_files("hook.early"))[::-1]

    # No page serves a URL in another spelling than its own. The hooks still run for it, so that one that
    # turns a visitor away answers before the URL is said not to exist. A method that no file can be
    # named for is served by no page either, not even by a "default" one.
    page, remainder = find_page([*methods, "default"] if methods and is_canonical else [])

    if page:
        params["remainder"] = remainder

    return (early_hooks, page, methods)


def turn_down(abort, methods, is_canonical):
    """Abort a request that no page serves, with the status that says why.

    501 if no file can be named for its method, so that nothing implements it anywhere. 405 if the URL
    has a page for other methods, which the Allow header then lists. 404 if it has none for any method,
    or is in another spelling than the one it is served in.
    """
    if not methods:
        abort(501)
    allowed = allowed_methods() if is_canonical else None
    if allowed:
        abort(405, valid_methods=allowed)
    abort(404)


def allowed_methods():
    """Return the methods that the URL has a page for, as an Allow header lists them.

    They are the methods of the files that find_page() looks for. None of those is a "default" file,
    which would have served the request.
    """
    methods, state = set(), request_state.get()
    for depth, (_, name, listing) in enumerate(state.levels):
        kinds = ("tree",) if state.segments[depth:] else ("page", "tree")
        methods |= {method for kind, method in listing.pages.get(name, ()) if kind in kinds}
    # a file for GET answers HEAD as well
    return sorted(method.upper() for method in methods | ({"head"} if "get" in methods else set()))


def find_page(methods):
    """Return (path, remainder) for the file of the most specific page handler that serves the URL.

    remainder is the segments of the URL below the path of the handler. A "page" file serves its own
    path. A "tree" file serves its own path and every path below it, so it is the only kind looked for
    above the path of the URL. At one path the method counts before the kind: "page.get", then
    "tree.get", then "page.default", then "tree.default".
    """
    state = request_state.get()
    for depth in reversed(range(len(state.levels))):
        path, name, listing = state.levels[depth]
        # a level is as deep as the number of segments that lead to it, and the rest are below it
        remainder = state.segments[depth:]
        kinds = ("tree",) if remainder else ("page", "tree")
        for suffix in [f"{kind}.{method}" for method in methods for kind in kinds]:
            if listing.kinds.get(f"{name}.{suffix}.py") == "file":
                return f"{path}.{suffix}.py", remainder
    return None, None


def find_files(suffix):
    """Yield the file with a suffix after its name, for every level that has one, the most specific first.

    The suffix is "hook.early" or "hook.late" for a hook, and a status for an error handler. Every hook
    between the site root and the URL runs, so that a hook added for one section cannot switch off a check
    made by a hook above it. A hook is not named for a method, so it runs whatever the method of the request
    is, and nothing beside it can take its place for one.
    """
    for path, name, listing in reversed(request_state.get().levels):
        if listing.kinds.get(f"{name}.{suffix}.py") == "file":
            yield f"{path}.{suffix}.py"


def get_url_segments(url_path_str):
    """Return the segments of a URL path, leaving out the ones that do not name anything in the site.

    A path that anything is left out of is not served: run_files() compares it with the path that the segments
    spell. Its segments are still used, to find the hooks and the error handlers on the way to the page
    that it resembles.
    """
    url_path_str = url_path_str.replace("\\", "/")  # path traversal protection
    # ".." is dropped as path traversal protection, and "." with it: neither names anything in a site
    return [part for part in url_path_str.split("/") if part and part != ".." and part != "."]


def find_levels(site_dir, site_name, segments, params):
    """Set the levels of request_state to (path, name, listing) for the site and each URL segment beneath it.

    The site comes first. The handler files of a level are named after name, their paths start with
    path, and listing is the listing of the directory they are in. Each directory is read once, here, and
    whatever is looked up later is looked up in these listings: the filesystem is never asked about a
    name. A listing has each name once, in the spelling it has on disk, and has no links in it. So a file
    that could also be opened in another letter case, by a short name or through a link is found by one
    URL only. That goes for the site too: site_name is looked up as it is in the listing of site_dir, so
    one that is a path names nothing there. Nothing lists site_dir itself, so it is resolved, and can be
    spelled in any way that leads to it.

    The levels stop at the first segment that is not a directory under that exact name, so the work done
    for a request depends on how deep the site is, and not on how long a URL the client sends. Where a
    placeholder stands for a segment, name is the placeholder, and the segment is added to params as the
    value of the parameter that the placeholder names.
    """
    # realpath() starts a path that is not absolute at the working directory. fspath() makes a str of a
    # name that is a path, as a name has to be to be looked up in a listing.
    site_dir, site_name = os.path.realpath(site_dir), os.fspath(site_name)
    site_listing = load_directory(site_dir)
    # A site_dir that is not a directory, such as a relative path read from another working directory,
    # once found nothing: every URL was a 404, with nothing in the log to say why.
    if site_listing is nothing_listed:
        raise ValueError(f"app_map() returns a site_dir that is not a directory: {site_dir}")
    # So did a site_name that names nothing in it, as one that is misspelled or a path does.
    if site_name not in site_listing.names:
        raise ValueError(f"app_map() returns a site_name that names nothing in {site_dir}: {site_name!r}")
    # The levels are in request_state while they are found. So a placeholder that is refused below is
    # answered by the error handler and the late hooks of the levels above it.
    site = (f"{site_dir}{os.sep}{site_name}", site_name, site_listing)
    levels = request_state.get().levels = [site]
    for segment in segments:
        path, name, listing = levels[-1]
        if listing.kinds.get(name) != "dir":
            break
        # the level above is a directory, and the next level is whatever in it is named for the segment
        listing = load_directory(path)
        placeholder = find_placeholder(path, listing, segment)
        if placeholder:
            if placeholder[1:-1] in params:
                raise ValueError(f"{placeholder} in {path} has the name of another parameter")
            params[placeholder[1:-1]] = segment
        name = placeholder or segment
        # Not os.path.join(): on windows it reads a segment such as "D:foo" as a path on another drive.
        levels.append((f"{path}{os.sep}{name}", name, listing))


def find_placeholder(directory, listing, segment):
    """Return the placeholder in a directory that stands for a URL segment, or None if none does.

    A name in braces that could be the name of a parameter, such as {user_id}, stands for any one
    segment. It does not stand for a segment that something in the directory is named for, whatever that
    is: if a hook is all there is for /users/admin, the hook still has to run for that URL.
    """
    if not listing.placeholders or (segment in listing.names and segment not in listing.placeholders):
        return None
    if len(listing.placeholders) > 1:
        raise ValueError(f"{directory} has more than one placeholder: {', '.join(listing.placeholders)}")
    return listing.placeholders[0]


def load_directory(directory):
    """Return the listing of a directory: see list_directory().

    A directory is read again only when its modification time changes, which adding, removing or
    renaming something in it does, and for as long as that time is not settled: see is_settled(). A
    directory that is not there has nothing in it.
    """
    try:
        version = os.stat(directory).st_mtime_ns
        cached = directory_listings.get(directory)
        if not cached or cached[0] != version:
            cached = (version, list_directory(directory))
            if is_settled(version):
                directory_listings[directory] = cached
    except (FileNotFoundError, NotADirectoryError):
        return nothing_listed
    return cached[1]


def list_directory(directory):
    """Return the Listing of a directory, read from the disk.

    kinds is {name: "file" or "dir"} for every file and directory that is not a link, so that nothing
    is found through a link. names is what the entries are named for: the file users.page.get.py, the file
    users.404.py and the directory users are all named for "users". placeholders is the names among them
    that are placeholders. pages is {name: {(kind, method)}} for the page handlers among the files, where
    users.page.get.py is ("page", "get") for "users".
    """
    kinds, names, pages = {}, set(), {}
    with os.scandir(directory) as entries:
        for entry in entries:
            names.add(handler_suffix.sub("", entry.name))
            # a symbolic link that is not followed is neither a file nor a directory
            is_file, is_dir = entry.is_file(follow_symlinks=False), entry.is_dir(follow_symlinks=False)
            if (is_file or is_dir) and not is_windows_link(entry):
                kinds[entry.name] = "file" if is_file else "dir"
                page = is_file and page_file.fullmatch(entry.name)
                if page:
                    pages.setdefault(page[1], set()).add((page[2], page[3]))
    in_braces = (name for name in names if name.startswith("{") and name.endswith("}"))
    return Listing(kinds, names, sorted(name for name in in_braces if name[1:-1].isidentifier()), pages)


def is_windows_link(entry):
    """Return True if windows says that an entry of a directory stands for another path.

    A junction does, and scandir() calls it a directory. The tag comes with the listing, so looking at it
    does not ask the disk again.
    """
    return os.name == "nt" and bool(entry.stat(follow_symlinks=False).st_reparse_tag & name_surrogate_bit)


def run_func_with_dict(input_dict, func, source):
    """Call func, passing each of its parameters the value of the same name in input_dict.

    A parameter after a "*" is passed by name, and every other one in its place. The parameters are read
    with inspect.signature(). It sees through a decorator that uses functools.wraps, it knows a method, a
    partial and an object that can be called, and it is asked not to run an annotation: see
    signature_options. source says what func is: the path of a handler file, or "app_map()". The error
    for a parameter that is not available starts with it, and asks func itself for nothing, not even its
    name.
    """
    values, by_name = [], {}
    for param in inspect.signature(func, **signature_options).parameters.values():
        # one that takes whatever is left over is passed nothing
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.name in input_dict:
            value = input_dict[param.name]
        elif param.default is not param.empty:
            value = param.default
        else:
            raise TypeError(
                f"{source} asks for the parameter {param.name!r}, which is not available. "
                f"Available parameters: {', '.join(sorted(input_dict))}"
            )
        if param.kind == param.KEYWORD_ONLY:
            by_name[param.name] = value
        else:
            values.append(value)
    return func(*values, **by_name)


def static_file(request, response, abort):
    """Send the file at the path of the URL. This is a page handler, for a handler file to use as main().

    No file is sent unless a handler file sends it, so a file that is left in a site by mistake is not
    public. A handler file with the one line "from cylinder import static_file as main" serves the file
    that it is named for if it is a "page" file, and every file beneath its path if it is a "tree" file.
    Where the URL is not the path of a file, or the file is a handler file or a copy of one, hidden or a
    link, the answer is a 404. Any other python file is a file like any other, and is sent.
    """
    state = request_state.get()
    levels = state.levels
    path, name, listing = levels[-1]
    # The last level is the path of the URL only if the levels reached the last segment. They stop above
    # a URL that goes below something that is not a directory, and no file is at such a URL.
    has_more_segments = len(state.segments) >= len(levels)
    # the name of the site itself may start with a dot
    is_hidden = any(part.startswith(".") for _, part, _ in levels[1:])
    # a handler file is code that runs here, and neither it nor a copy of it is sent
    is_handler_source = handler_source.search(name)
    if has_more_segments or is_hidden or is_handler_source or listing.kinds.get(name) != "file":
        abort(404)
    stat = os.stat(path)
    mimetype, content_encoding = mime_types.guess_type(path, strict=False)
    response.mimetype = mimetype or "application/octet-stream"
    # A compressed file is described as what is inside it, with its compression as the encoding, so
    # that a page can use a pre-compressed asset such as script.js.br directly.
    if content_encoding:
        response.content_encoding = content_encoding
    response.content_length = stat.st_size
    response.last_modified = stat.st_mtime
    # the header as it is sent: an ETag is written in quotes
    etag = response.headers["ETag"] = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    # a browser has to ask before it reuses its copy, so that an edited file is never shown stale
    response.cache_control.no_cache = True
    # If-Match is answered here and kept from werkzeug, which sends the file with the 412, takes "*" for a
    # tag that no file has, and does not look at the header for a Range that it can serve. The header
    # lists the tags that the client has, or is "*" for any. A weak one, after W/, is never the file's.
    if_match = request.headers.get("If-Match")
    if if_match and not {"*", etag} & {tag.strip() for tag in if_match.split(",")}:
        abort(412)
    # If-Unmodified-Since counts only without an If-Match, and werkzeug does nothing with it. A value that
    # is not a date is read as None. Last-Modified is in whole seconds, as the date that a client sends is.
    since = request.if_unmodified_since
    if not if_match and since and response.last_modified > since:
        abort(412)
    environ = request.environ | {"HTTP_IF_MATCH": ""}
    # answers If-None-Match and If-Modified-Since with a 304, and Range with a 206 or a 416
    response.make_conditional(environ, accept_ranges=True, complete_length=stat.st_size)
    # The body is set after make_conditional(), which cuts a Range out of a body that is already there
    # by reading it from the start. So the file is read from the first byte that is asked for.
    start, stop = 0, stat.st_size
    if response.status_code == 206:  # noqa: PLR2004
        start, stop = response.content_range.start, response.content_range.stop
    body = read_file_in_chunks(path, start, stop - start)
    # Opens the file, and reads none of it. A file that cannot be opened, as one that another program has
    # locked, fails here, where Cylinder answers it, and not after the server was given the headers of a 200.
    next(body)
    response.response = body
    return response


def read_file_in_chunks(file_path, start, length, chunk_size=65536):
    """Yield b"" once the file is open, then length bytes of it, from the byte at start.

    The file is closed when the last byte has been read, or when the generator is closed or thrown away, as
    it is where none of the file is sent. Under ASGI each chunk is made on the request's thread, and the trip
    there and back costs more than reading the chunk: a file sent in chunks of 64 KiB took a third of the time
    that it took in chunks of 16 KiB.
    """
    with open(file_path, "rb") as f:
        yield b""
        f.seek(start)
        while length and (data := f.read(min(chunk_size, length))):
            length -= len(data)
            yield data


def abort_with_description(aborter, status, description=None, **kwargs):
    """Abort with the class of a status, giving it the argument after the status as its description.

    The description is passed by name, whatever the class takes first: Werkzeug's class for 405 takes the
    methods of an Allow header, and its class for 416 the length of a file. Anything else that a class takes
    is passed by name as well. A status that has no class is a LookupError, and a response is sent as it is.
    """
    aborter(status, description=description, **kwargs)


class HTTPRedirect(werkzeug.exceptions.HTTPException):
    """What abort() raises for a redirect status. Its description is the URL that the client is sent to."""

    def __init__(self, location=None):
        # A redirect with nowhere to go once went to "/", and a browser keeps a 301 there as the new address.
        if not isinstance(location, str) or not location:
            raise TypeError(f"abort({self.code}) needs the URL to redirect to, as a str; got {location!r}")
        # The response is made here, and its URL read as werkzeug reads it when it sends the response, so that
        # a URL that cannot be sent, such as "//[" or one with a line break, is an error in the handler.
        werkzeug.urls.iri_to_uri(location)
        super().__init__(location, werkzeug.wrappers.Response("", self.code, {"Location": location}))


# abort() raises the class it finds for a status, so each status that redirects has a class of its own
redirects = {
    code: type(f"Redirect{code}", (HTTPRedirect,), {"code": code}) for code in (301, 302, 303, 307, 308)
}

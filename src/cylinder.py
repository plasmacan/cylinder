"""
Cylinder is a small, opinionated WSGI web framework built on top of werkzeug.

It is designed for developers who want web applications to stay simple,
readable, and predictable. By keeping routing visible in the filesystem and avoiding unnecessary
abstractions, Cylinder makes applications easier to reason about and easier to troubleshoot.

Key features include:

- File-based routing that reflects the URL structure on disk
- Minimal configuration and explicit application wiring
- Support for hooks, custom error handlers, and method-based routing via filenames

Cylinder aims to provide just enough structure to guide development without
hiding how the application works.

"""

import importlib.util
import inspect
import logging
import mimetypes
import os
import pathlib
import re
import secrets
import sys
import time
from datetime import datetime
from types import SimpleNamespace
import traceback
from collections import deque

import werkzeug
import werkzeug.http
import werkzeug.local
import werkzeug.test
import werkzeug.wsgi

__author__ = "Chris Wheeler, Nick Gray"
__copyright__ = "Copyright 2026, The Plasma Foundation Inc."
__credits__ = ["Chris Wheeler", "Nick Gray"]
__license__ = "Apache-2.0"
__version__ = "v0.8.0"
__email__ = "Chris Wheeler <grintor@gmail.com>"
__status__ = "Production"


werkzeug_local = werkzeug.local.Local()
global_proxy = werkzeug_local("global_proxy")
# what the modules of each handler file used so far are made from, as {path: (version, spec, code)}; see
# get_code()
handler_code = {}
# what follows the name in the filename of a page handler, a hook or an error handler
handler_suffix = re.compile(r"\.(?:(?:page|tree)\.[^.]+|hook\.(?:early|late)|\d+)\.py$")
# the filename of a hook as one was named when hooks were named for a method, as (name, early or late);
# see list_directory()
old_hook_file = re.compile(r"(.+)\.(early|late)\.[a-z]+\.py")
# the filename of a page handler, as (name, kind, method): a method is put into it in lowercase letters
page_file = re.compile(r"(.+)\.(page|tree)\.([a-z]+)\.py")
# An extension that python gives to code, anywhere in a filename: ".py", ".py" and one more letter as in
# .pyc and .pyz, or .pyzw. No letter follows it, so it is found in handler.py~ and handler.py.bak, which
# are copies of source, and not in summary.pypi.csv, where ".py" only begins a longer word.
python_extension = re.compile(r"\.py(?:zw|[a-z])?(?![a-z])", re.IGNORECASE)
# every directory read so far, as {directory: (version, kinds, names, placeholders, pages)}; see
# load_directory()
directory_listings = {}
# what load_directory() returns for a directory that has nothing in it
nothing_listed = ({}, frozenset(), (), {})
# On windows, the bit that is set in the tag of every reparse point that stands for another path, as a
# symbolic link and a junction do. Microsoft calls such a tag a name surrogate.
name_surrogate_bit = 0x20000000

log_formatter = logging.Formatter(
    "%(levelname)s %(timestamp)s %(filename)s:%(lineno)s %(request_id)s\n    %(message)s\n",
    "%Y-%m-%d %H:%M:%S%z",
)


def get_app(
    app_map,
    log_level=logging.DEBUG,
    log_handler=None,
    request_id_header=None,
    abort_extra=None,
):
    if not callable(app_map):
        raise ValueError("app_map must be a function")

    logger = configure_logging(log_level, log_handler or logging.StreamHandler(sys.stderr))
    abort = werkzeug.exceptions.Aborter(extra=redirects | (abort_extra or {}))

    def app(environ, start_response):
        request = werkzeug.wrappers.Request(environ, shallow=True)
        werkzeug_local.global_proxy = SimpleNamespace()
        # Not time.time(): that is the system clock, which can be set while a request runs. This clock
        # only goes forward.
        global_proxy.start_time = time.perf_counter()
        # Random, not taken from the clock: requests in other threads and worker processes can start in
        # the same instant, and each needs an ID of its own.
        global_proxy.request_id = (
            request.headers.get(request_id_header) or f"req_{secrets.randbits(52):013X}"
        )
        # no handler file can be found until app_map() has chosen a site
        global_proxy.search_paths = deque()
        # what this request has read from each directory so far; see read_directory()
        global_proxy.listings = {}
        params = global_proxy.param_dict = {"request": request, "abort": abort, "logger": logger}
        request_line = (
            request.remote_addr,
            request.method,
            request.url,
            environ.get("SERVER_PROTOCOL", ""),
        )
        logger.debug("INCOMING_REQUEST: %s %s %s %s", *request_line)

        response = params["response"] = werkzeug.wrappers.Response()
        late_hooks = []
        try:
            try:
                app_map_response = run_func_with_dict(params, app_map, app_map.__module__)
                site_dir, site_name, appended_args = (*app_map_response, None)[:3]
                params.update(appended_args or {})
                # there is no exception yet; set here so that handlers can always ask for "e"
                params["e"] = None

                site_root = get_site_root(site_dir, site_name)
                # the path as the server passed it: in request.path, werkzeug has already merged the
                # slashes at the start into one
                url_path = werkzeug.wsgi.get_path_info(environ)
                segments = global_proxy.url_segments = get_url_segments(url_path)
                # nothing in the URL is accounted for until get_processors() matches a page handler
                params["remainder"] = list(segments)
                # every parameter is in params by now, so that a placeholder cannot take the name of one
                global_proxy.search_paths = get_search_paths(site_root, segments, params)

                # A URL is served in one spelling only: the one that get_url_segments() had nothing to
                # leave out of. The slash at the start is not compared, because a server may pass the
                # root of the site as an empty path.
                is_canonical = url_path.removeprefix("/") == "/".join(segments)
                early_hooks, page, late_hooks, methods = get_processors(request.method, is_canonical)
                for early_hook in early_hooks:
                    response = process_module(early_hook, response, params, logger)
                if not page:
                    turn_down(abort, methods, is_canonical)
                response = process_module(page, response, params, logger, shallow_request=False)
            except Exception as error:
                response = handle_error(error, response, params, logger)

            for late_hook in late_hooks:
                try:
                    response = process_module(late_hook, response, params, logger)
                except Exception as error:
                    # A late hook that fails is answered with its own error, and is not run a second
                    # time. The late hooks above it still run, on that error.
                    response = handle_error(error, response, params, logger)

        except Exception as error:
            # the error handling itself failed, for example in a 500 handler that raises
            logger.error("".join(traceback.format_exception(error)))
            response = werkzeug.exceptions.InternalServerError().get_response()

        finally:
            ms = round((time.perf_counter() - global_proxy.start_time) * 1000)
            logger.info(
                "%s %s %s %s | %s | request completed in %s ms", *request_line, response.status, ms
            )

        return response(environ, start_response)

    app.logger = logger
    app.test_client = lambda: werkzeug.test.Client(app)

    logger.debug("Plasma cylinder energized. Awaiting requests.")

    return app


def configure_logging(log_level, log_handler):
    """Return the logger that every app logs through, set up to write to log_handler.

    A record is written by the thread that logs it, before the call that logs it returns: handing each
    record to a thread of its own cost more than writing it. For a handler that is slow, the standard
    library has QueueHandler, which does hand its records to another thread.
    """
    log_handler.setFormatter(log_formatter)
    logger = logging.getLogger("cylinder")
    logger.propagate = False
    logger.setLevel(log_level)
    logger.handlers.clear()
    logger.addHandler(log_handler)
    logger.addFilter(add_request_fields)
    return logger


def add_request_fields(record):
    """Give a log record the fields that log_formatter uses beside the standard ones. A logging filter."""
    try:
        record.request_id = global_proxy.request_id
    except RuntimeError:
        # logged by a thread that has served no request, as the line that get_app() logs can be
        record.request_id = ""
    created = datetime.fromtimestamp(record.created).astimezone()
    record.timestamp = created.isoformat(timespec="microseconds")
    return True


def handle_error(error, response, params, logger):
    """Return the response for an exception raised by app_map(), a hook or a handler."""
    if not isinstance(error, werkzeug.exceptions.HTTPException):
        original, error = error, werkzeug.exceptions.InternalServerError(original_exception=error)
        error.__cause__ = original  # so that a logged traceback shows what was actually raised
    params["e"] = error
    response = exception_response(error, response)
    logger.debug("abort code %s raised.", response.status_code)

    is_redirect = isinstance(error, HTTPRedirect)
    is_server_error = response.status_code == 500  # noqa: PLR2004
    if is_server_error:
        # Logged here, and not left to the 500 handler: that handler chooses what a visitor is told, and
        # one that logs nothing, or that cannot be loaded, must not keep what went wrong out of the log.
        logger.error("".join(traceback.format_exception(error)))
    handler = None if is_redirect else get_module(next(find_files(response.status_code), None))
    try:
        return process_module(handler, response, params, logger)
    except werkzeug.exceptions.InternalServerError as handler_error:
        if is_server_error:
            # The handler that failed is the 500 handler. It is not asked to answer for its own failure,
            # so that whatever it does, such as raising an alert, happens once. app() sends a plain 500.
            raise
        # an exception in any other error handler is a 500 error, and is handled like any other one
        return handle_error(handler_error, response, params, logger)
    except werkzeug.exceptions.HTTPException as handler_error:
        # An error handler that aborts or redirects has the last word. No other error handler runs for
        # it, so that two handlers can never send a request back and forth.
        params["e"] = handler_error
        return exception_response(handler_error, response)


def exception_response(error, response):
    """Return the response for an HTTP exception, keeping what was set up on the response it replaces."""
    if isinstance(error, HTTPRedirect):
        return replace_response(
            response, werkzeug.wrappers.Response("", error.code, {"Location": error.description})
        )
    return replace_response(response, error.get_response())


def process_module(module, response, params, logger, shallow_request=True):
    """Return the response after main() of a hook, a page handler or an error handler has run on it.

    Only a page handler is given a request whose body it can read. In a hook or an error handler the
    request is shallow, and reading the body raises an error unless the code sets request.shallow to
    False first. So nothing is done with the body of a request before the early hooks have let it in, or
    after something has turned it away, unless the code that does it says so. That holds for every
    request, so that a late hook which reads the body fails the first time it runs, and not the first
    time a visitor is turned away. It is set again for each module: what one of them allows itself does
    not carry over to the next.
    """
    params["response"] = response
    if not module:
        return response
    params["request"].shallow = shallow_request
    # A file is named by its path, here and in run_func_with_dict(). The name of its module can have a
    # number after it: see get_module().
    logger.debug("passing request to %s", module.__file__)
    start_time = time.perf_counter()
    try:
        response = validate_response(response, run_func_with_dict(params, module.main, module.__file__))
    except werkzeug.exceptions.HTTPException:
        raise
    except Exception as e:
        raise werkzeug.exceptions.InternalServerError(original_exception=e)
    ms = round((time.perf_counter() - start_time) * 1000)
    logger.debug("%s completed in %s ms", module.__file__, ms)
    return response


def replace_response(old_response, new_response):
    """Return new_response, carrying over what hooks and handlers had set up on old_response.

    The headers and cookies set on old_response are copied, and its call_on_close() callbacks will run
    when new_response is closed. Headers that describe old_response's body are left behind, and a header
    that new_response sets itself, such as the Location of a redirect, is not overridden. A Location, an
    ETag and an Accept-Ranges on old_response are left behind too.
    """
    # abort(response) raises an exception whose response is the one already in use
    if new_response is old_response:
        return new_response

    own_header_names = {name.lower() for name, _ in new_response.headers}
    for name, value in old_response.headers:
        is_cookie = name.lower() == "set-cookie"
        # A Location belongs to the redirect or the "201 Created" that it was set for. An ETag and an
        # Accept-Ranges belong to the body they were sent with: on an error, a browser could store the
        # error page under the ETag of the file, and later be told that the page is still current.
        is_tied_to_old_response = werkzeug.http.is_entity_header(name) or name.lower() in (
            "location",
            "etag",
            "accept-ranges",
        )
        if is_cookie or (name.lower() not in own_header_names and not is_tied_to_old_response):
            new_response.headers.add(name, value)

    new_response.call_on_close(old_response.close)
    return new_response


def validate_response(response_in, response_out):
    """Return response_in, after checking that response_out is either it or a body to give it."""
    if isinstance(response_out, (str, bytes)):
        response_in.data = response_out
    elif response_out is not response_in:
        is_response = isinstance(response_out, werkzeug.wrappers.Response)
        got = "a different Response" if is_response else type(response_out).__name__
        raise ValueError(
            f"must return the response passed in, or a str or bytes to use as its body; got {got}"
        )
    return response_in


def get_module(path):
    """Return a new module made by running the code of a handler file, or None where there is no file.

    While its code runs, the module is in sys.modules under its __name__. Code that makes a class often
    looks there for the module of the class: dataclasses does, to read an annotation that is a string.
    The name is taken out again when the code has run, which leaves nothing of a request behind.

    The name is the path of the file. Each request makes a module of its own from a file, so while
    another request is running the same file, the name is the path with a number after it. No request
    waits for a name: a file that is slow to run would hold up the others. And a name is not made new
    for each request, because some things are kept under the name of a module for as long as the
    process runs, as the logger that logging.getLogger(__name__) makes is.
    """
    if not path:
        return None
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

    Both are made only when the file has changed, and every request for the file uses the same two.
    Compiling is most of the cost of loading a file, and the code is still run for every request, so a
    handler file keeps no state between requests. The code is compiled from the source and not taken
    from python's bytecode cache: that cache compares modification times in whole seconds, so it misses
    an edit that keeps the file's length and is made within a second of the last one. The code of a file
    that was saved a moment ago is not kept either, for the same reason: see is_settled().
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

    Some filesystems keep times in whole seconds, and there a second change made in the same second
    leaves the time as it was. So what was read from a file or a directory is kept only once its time is
    more than two seconds old, and until then it is read again for every request.
    """
    return time.time_ns() - mtime_ns > 2 * 10**9


def get_processors(http_method, is_canonical):
    # HEAD is answered by the GET files unless a head-specific file exists at the same path.
    # werkzeug drops the response body of a HEAD request, so the GET files need no changes.
    methods = ["head", "get"] if http_method == "HEAD" else [http_method.lower()]
    # A method is put into the filename of a page, so it has to be letters only, and "default" already
    # names the page for every other method. No page can be written for a method that is neither. The
    # hooks run for it as they do for any request, and turn_down() then says it is not implemented.
    if http_method == "DEFAULT" or not http_method.isalpha():
        methods = []

    # early hooks run from the site root down to the URL, and late hooks from the URL back up
    early_hooks = find_hooks("early")[::-1]

    # No page serves a URL in another spelling than its own. The hooks still run for it, so that one that
    # turns a visitor away answers before the URL is said not to exist. A method that no file can be
    # named for is served by no page either, not even by a "default" one.
    processor, page_depth = find_page([*methods, "default"] if methods and is_canonical else [])

    if processor:
        global_proxy.param_dict["remainder"] = get_remainder(page_depth)

    late_hooks = find_hooks("late")

    return (early_hooks, processor, late_hooks, methods)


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

    They are the methods that find_page() could find a file for: those of the "page" and "tree" files at
    the path of the URL, and of the "tree" files above it. None of the files is a "default" one, which
    would have served the request.
    """
    methods = set()
    for depth, path in enumerate(global_proxy.search_paths):
        directory, name = os.path.split(path)
        kinds = ("tree",) if get_remainder(depth) else ("page", "tree")
        methods |= {method for kind, method in read_directory(directory)[3].get(name, ()) if kind in kinds}
    # a file for GET answers HEAD as well
    return sorted(method.upper() for method in methods | ({"head"} if "get" in methods else set()))


def find_page(methods):
    """Return (module, depth) for the most specific page handler that serves the URL.

    A "page" file serves its own path. A "tree" file serves its own path and every path below it, so it
    is the only kind looked for above the path of the URL. At one path the method counts before the
    kind: "page.get", then "tree.get", then "page.default", then "tree.default".
    """
    for depth, path in enumerate(global_proxy.search_paths):
        kinds = ("tree",) if get_remainder(depth) else ("page", "tree")
        for suffix in [f"{kind}.{method}" for method in methods for kind in kinds]:
            if is_exact_file(f"{path}.{suffix}.py"):
                return get_module(f"{path}.{suffix}.py"), depth
    return None, None


def find_hooks(when):
    """Return the early or the late hook of every path that has one, the most specific path first.

    Every hook between the site root and the URL runs, so that a hook added for one section cannot switch
    off a check made by a hook above it. A hook is not named for a method, so it runs whatever the method
    of the request is, and nothing beside it can take its place for one.
    """
    return [get_module(path) for path in find_files(f"hook.{when}")]


def find_files(suffix):
    """Yield the file with a suffix after its name, for every path that has one, the most specific first.

    The suffix is "hook.early" or "hook.late" for a hook, and a status for an error handler.
    """
    for path in global_proxy.search_paths:
        if is_exact_file(f"{path}.{suffix}.py"):
            yield f"{path}.{suffix}.py"


def is_exact_file(path):
    """Return True if path is a file that the listing of its directory names, and is not a link.

    A file can often be opened by another spelling of its name: in another letter case on windows and
    macOS, and on windows by a short name or with a dot added to the end. A listing has each name once,
    in the spelling it has on disk, so a file that is found there answers for one URL only. The
    filesystem is never asked about a name, so it does not matter which spellings it would accept.
    """
    return entry_kind(path) == "file"


def entry_kind(path):
    """Return "file" or "dir" if the listing of its directory says that path is one, and None if not.

    The directory is one that was found the same way, or the one that holds the site: see
    get_site_root(). So there is no link anywhere in a path that is found.
    """
    directory, name = os.path.split(path)
    return read_directory(directory)[0].get(name)


def get_remainder(depth):
    """Return the URL segments below search_paths[depth], in URL order."""
    matched_count = len(global_proxy.search_paths) - 1 - depth
    return global_proxy.url_segments[matched_count:]


def get_url_segments(url_path_str):
    """Return the segments of a URL path, leaving out the ones that do not name anything in the site.

    A path that anything is left out of is not served: app() compares it with the path that the segments
    spell. Its segments are still used, to find the hooks and the error handlers on the way to the page
    that it resembles.
    """
    url_path_str = url_path_str.replace("\\", "/")  # path traversal protection
    # ".." is dropped as path traversal protection; "." because pathlib would discard it anyway
    return [part for part in url_path_str.split("/") if part and part != ".." and part != "."]


def get_site_root(site_dir, site_name):
    """Return the root of a site: the path of its directory, which its files for "/" are named after.

    Every name is looked up in the listing of its directory, and nothing lists the directory that holds
    the site, where every search starts. site_dir is resolved, so it can be spelled in any way that leads
    to it: through a symlink, with a "..", or (on windows) in another letter case. A site_name that names
    directories of its own has to spell them exactly. Where it does not, the request is shown an empty
    directory in place of the one that holds the site, and so finds nothing.
    """
    # realpath() starts a path that is not absolute at the working directory. It is asked directly: a
    # pathlib.Path that resolves itself calls it too, and takes half as long again to do so.
    site_dir = pathlib.Path(os.path.realpath(site_dir))
    site_root = site_dir / site_name
    holder = os.path.dirname(site_root)
    if holder != str(site_dir) and os.path.realpath(holder) != holder:
        global_proxy.listings[holder] = nothing_listed
    return site_root


def get_search_paths(site_path, url_segments, params):
    """Return the paths that a handler file can be named after, the most specific first.

    The file for a path is in the directory above it, so nothing can match below a directory that does
    not exist under that exact name, and the paths stop there. The work done for a request then depends
    on how deep the site is, and not on how long a URL the client sends.

    Where a placeholder stands for a segment, the path has the name of the placeholder in the segment's
    place, and the segment is added to params as the value of the parameter the placeholder names.
    """
    results = deque([site_path])
    for segment in url_segments:
        directory = str(results[0])
        if entry_kind(directory) != "dir":
            break
        placeholder = find_placeholder(directory, segment)
        if placeholder:
            if placeholder[1:-1] in params:
                raise ValueError(f"{placeholder} in {directory} has the name of another parameter")
            params[placeholder[1:-1]] = segment
        # Built from a string, not with the "/" operator. On windows the operator reads a segment
        # such as "D:foo" as a path on another drive, and "C:foo" as plain "foo".
        results.appendleft(pathlib.Path(f"{directory}{os.sep}{placeholder or segment}"))
    return results


def find_placeholder(directory, segment):
    """Return the placeholder in directory that stands for a URL segment, or None if none does.

    A name in braces that could be the name of a parameter, such as {user_id}, stands for any one
    segment. It does not stand for a segment that something in the directory is named for, whatever that
    is: if a hook is all there is for /users/admin, the hook still has to run for that URL.
    """
    names, placeholders = read_directory(directory)[1:3]
    if not placeholders or (segment in names and segment not in placeholders):
        return None
    if len(placeholders) > 1:
        raise ValueError(f"{directory} has more than one placeholder: {', '.join(placeholders)}")
    return placeholders[0]


def read_directory(directory):
    """Return load_directory(directory), asking the disk about each directory once in a request.

    However many names a request looks up in a directory, it sees one state of it.
    """
    listings = global_proxy.listings
    if directory not in listings:
        listings[directory] = load_directory(directory)
    return listings[directory]


def load_directory(directory):
    """Return (kinds, names, placeholders, pages) for what is in a directory: see list_directory().

    A directory is read again only when its modification time changes, which adding, removing or
    renaming something in it does, and for as long as that time is not settled: see is_settled(). A
    directory that is not there has nothing in it.
    """
    try:
        version = os.stat(directory).st_mtime_ns
        cached = directory_listings.get(directory)
        if not cached or cached[0] != version:
            cached = (version, *list_directory(directory))
            if is_settled(version):
                directory_listings[directory] = cached
    except (FileNotFoundError, NotADirectoryError):
        return nothing_listed
    return cached[1:]


def list_directory(directory):
    """Return (kinds, names, placeholders, pages), read from the disk.

    kinds is {name: "file" or "dir"} for every file and directory that is not a link, so that nothing
    is found through a link. names is what the entries are named for: the file users.page.get.py, the file
    users.404.py and the directory users are all named for "users". placeholders is the names among them
    that are placeholders. pages is {name: {(kind, method)}} for the page handlers among the files, where
    users.page.get.py is ("page", "get") for "users".

    A hook was named for a method once, as admin.early.default.py. A file that still has such a name is
    an error, and not a file that is passed over: a hook that was not renamed would no longer run, and
    what it checks would go unchecked with nothing to show for it.
    """
    kinds, names, pages = {}, set(), {}
    with os.scandir(directory) as entries:
        for entry in entries:
            old_hook = old_hook_file.fullmatch(entry.name)
            if old_hook:
                raise ValueError(
                    f"{entry.name} in {directory} is named for a method, and a hook no longer is. "
                    f"Name it {old_hook[1]}.hook.{old_hook[2]}.py, and have it check request.method if "
                    f"it is not for every method."
                )
            names.add(handler_suffix.sub("", entry.name))
            # a symbolic link that is not followed is neither a file nor a directory
            is_file, is_dir = entry.is_file(follow_symlinks=False), entry.is_dir(follow_symlinks=False)
            if (is_file or is_dir) and not is_windows_link(entry):
                kinds[entry.name] = "file" if is_file else "dir"
                page = is_file and page_file.fullmatch(entry.name)
                if page:
                    pages.setdefault(page[1], set()).add((page[2], page[3]))
    in_braces = (name for name in names if name.startswith("{") and name.endswith("}"))
    return kinds, names, sorted(name for name in in_braces if name[1:-1].isidentifier()), pages


def is_windows_link(entry):
    """Return True if windows says that an entry of a directory stands for another path.

    A junction does, and scandir() calls it a directory. The tag comes with the listing, so looking at it
    does not ask the disk again.
    """
    return os.name == "nt" and bool(entry.stat(follow_symlinks=False).st_reparse_tag & name_surrogate_bit)


def injected_parameters(func):
    """Return (name, default) for each parameter of func that is passed in by name: its positional ones.

    The default is inspect.Parameter.empty where there is none. A plain function is asked itself, where
    inspect.signature() reads the same from, in a tenth of the time. Anything else is left to
    inspect.signature(): it sees through decorators that use functools.wraps, and it knows a method, a
    partial and an object that can be called.
    """
    if (
        inspect.isfunction(func)
        and not hasattr(func, "__wrapped__")
        and not hasattr(func, "__signature__")
    ):
        names = func.__code__.co_varnames[: func.__code__.co_argcount]
        defaults = func.__defaults__ or ()
        return zip(names, (inspect.Parameter.empty,) * (len(names) - len(defaults)) + defaults)
    positional_kinds = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    parameters = inspect.signature(func).parameters.values()
    return [(param.name, param.default) for param in parameters if param.kind in positional_kinds]


def run_func_with_dict(input_dict, func, source):
    """Call func, passing each of its positional parameters the value of the same name in input_dict.

    source is where func is from. The error for a parameter that is not available gives it.
    """
    values = []
    for name, default in injected_parameters(func):
        if name in input_dict:
            values.append(input_dict[name])
        elif default is not inspect.Parameter.empty:
            values.append(default)
        else:
            raise TypeError(
                f"{func.__name__}() in {source} asks for the parameter {name!r}, "
                f"which is not available. Available parameters: {', '.join(sorted(input_dict))}"
            )
    return func(*values)


def static_file(request, response, abort):
    """Send the file at the path of the URL. This is a page handler, for a handler file to use as main().

    No file is sent unless a handler file sends it, so a file that is left in a site by mistake is not
    public. A handler file with the one line "from cylinder import static_file as main" serves the file
    that it is named for if it is a "page" file, and every file beneath its path if it is a "tree" file.
    Where the URL is not the path of a file, or the file is code, hidden or a link, the answer is a 404.
    """
    # search_paths[0] is the path of the URL only if search_paths reached the last segment. It stops
    # above a URL that goes below something that is not a directory, and no file is at such a URL.
    path = global_proxy.search_paths[0]
    is_hidden = any(part.startswith(".") for part in path.relative_to(global_proxy.search_paths[-1]).parts)
    is_python = python_extension.search(path.name)
    if get_remainder(0) or is_hidden or is_python or not is_exact_file(str(path)):
        abort(404)
    stat = os.stat(path)
    mimetype, content_encoding = mimetypes.guess_type(path, strict=False)
    response.mimetype = mimetype or "application/octet-stream"
    # A compressed file is described as what is inside it, with its compression as the encoding, so
    # that a page can use a pre-compressed asset such as script.js.br directly. The cost is that a
    # browser also decompresses a download such as backup.tar.gz in transit; the docs show how a
    # handler that calls this one opts a directory out.
    if content_encoding:
        response.content_encoding = content_encoding
    response.content_length = stat.st_size
    response.last_modified = stat.st_mtime
    response.set_etag(f"{stat.st_mtime_ns:x}-{stat.st_size:x}")
    # A browser must check with the server before reusing its copy, so that an edited file is never
    # shown stale. The check is cheap: an unchanged file is answered with a 304 and no body.
    response.cache_control.no_cache = True
    response.response = read_file_in_chunks(path)
    # answers If-None-Match and If-Modified-Since with a 304, and Range with a 206 or a 416
    response.make_conditional(request, accept_ranges=True, complete_length=stat.st_size)
    return response


def read_file_in_chunks(file_path, chunk_size=16384):
    with open(file_path, "rb") as f:
        while data := f.read(chunk_size):
            yield data


class HTTPRedirect(werkzeug.exceptions.HTTPException):
    description = "/"  # set description to redirect URL destination
    name = "HTTPRedirect"


# abort() raises the class it finds for a status, so each status that redirects has a class of its own
redirects = {
    code: type(f"Redirect{code}", (HTTPRedirect,), {"code": code}) for code in (301, 302, 303, 307, 308)
}

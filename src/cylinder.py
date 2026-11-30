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
import logging.handlers
import mimetypes
import os
import pathlib
import queue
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

__author__ = "Chris Wheeler, Nick Gray"
__copyright__ = "Copyright 2026, The Plasma Foundation Inc."
__credits__ = ["Chris Wheeler", "Nick Gray"]
__license__ = "Apache-2.0"
__version__ = "v0.2.3"
__email__ = "Chris Wheeler <grintor@gmail.com>"
__status__ = "Production"


log_queue_length = 1000
werkzeug_local = werkzeug.local.Local()
global_proxy = werkzeug_local("global_proxy")

log_formatter = logging.Formatter(
    "%(levelname)s %(timestamp)s %(filename)s:%(lineno)s %(request_id)s\n    %(message)s\n",
    "%Y-%m-%d %H:%M:%S%z",
)


# ruff: disable[C901, PLR0915]
def get_app(
    app_map,
    log_level=logging.DEBUG,
    log_handler=None,
    request_id_header=None,
    abort_extra=None,
):
    if not callable(app_map):
        raise ValueError("app_map must be a function")

    if not log_handler:
        log_handler = logging.StreamHandler(sys.stderr)

    logger, log_queue, log_listener = configure_logging(
        log_level=log_level,
        log_handler=log_handler,
    )

    def app(environ, start_response):
        request = werkzeug.wrappers.Request(environ, shallow=True)
        werkzeug_local.global_proxy = SimpleNamespace()

        app.abort = werkzeug.exceptions.Aborter(
            extra={
                301: RedirectMovedPermanently,
                302: RedirectFound,
                303: RedirectSeeOther,
                307: RedirectTemporaryRedirect,
                308: RedirectPermanentRedirect,
            }
            | (abort_extra or {})
        )

        global_proxy.param_dict = {
            "request": request,
            "abort": app.abort,
            "logger": logger,
        }

        response = werkzeug.wrappers.Response()

        app_map_response = run_func_with_dict({"response": response} | global_proxy.param_dict, app_map)

        site_dir, site_name, appended_args = (*app_map_response, None)[:3]

        global_proxy.param_dict.update(appended_args or {})
        # there is no exception yet; set here so that handlers can always ask for "e"
        global_proxy.param_dict["e"] = None

        # resolved so that a symlink, a "..", or (on windows) different letter case in the working
        # directory or site_dir cannot fail the exact-path comparisons made when matching files
        site_path = (pathlib.Path.cwd() / site_dir).resolve()
        site_root = site_path / site_name
        global_proxy.search_paths = get_search_paths(site_root, request.path)
        # nothing in the URL is accounted for until get_processors() matches a page handler
        global_proxy.param_dict["remainder"] = get_remainder(len(global_proxy.search_paths) - 1)

        global_proxy.site_path = site_path
        global_proxy.start_time = time.time()

        global_proxy.request_id = (
            request.headers.get(request_id_header)
            or f"req_{format(int(global_proxy.start_time * 1000000), 'X')[::-1]}"
        )

        logger.debug(
            "INCOMING_REQUEST: %s %s %s %s",
            request.remote_addr,
            request.method,
            request.url,
            request.environ.get("SERVER_PROTOCOL", ""),
        )

        global_proxy.module_chain = None, None, None
        module = None
        late_hook = None
        try:
            global_proxy.module_chain = get_processors(request.method)
            early_hook, _, late_hook = global_proxy.module_chain
            if not global_proxy.module_chain[1]:
                app.abort(501)

            for module in global_proxy.module_chain:
                shallow_request = module is early_hook
                response = process_module(
                    module, response, global_proxy.param_dict, logger, shallow_request
                )
            return response(environ, start_response)

        except HTTPRedirect as e:
            global_proxy.param_dict.update({"e": e})
            logger.debug("abort redirect %s raised.", e.code)
            redirect = werkzeug.wrappers.Response("", e.code, {"Location": e.description})
            response = replace_response(response, redirect)

            if module and module is late_hook:
                return response(environ, start_response)

            if late_hook:
                response = process_module(
                    late_hook,
                    response,
                    global_proxy.param_dict,
                    logger,
                )

            return response(environ, start_response)

        except (
            werkzeug.exceptions.HTTPException,
            werkzeug.exceptions.InternalServerError,
        ) as ex:
            global_proxy.param_dict.update({"e": ex})
            response = replace_response(response, ex.get_response())
            ex_code = response.status_code
            logger.debug("abort code %s raised.", ex_code)
            custom_handler = get_http_error_handler(ex_code)
            if not custom_handler:
                logger.debug("no custom handler registered for error %s", ex_code)
                if ex_code == 500:  # noqa: PLR2004
                    logger.error("".join(traceback.format_exception(ex)))
            else:
                try:
                    response = process_module(
                        custom_handler,
                        response,
                        global_proxy.param_dict,
                        logger,
                    )
                except werkzeug.exceptions.InternalServerError as e:
                    # an exception in the exception handler becomes a 500 error
                    global_proxy.param_dict.update({"e": e})
                    custom_handler = get_http_error_handler(500)
                    if not custom_handler:
                        logger.error("".join(traceback.format_exception(e)))
                    response = process_module(
                        custom_handler,
                        replace_response(response, e.get_response()),
                        global_proxy.param_dict,
                        logger,
                    )

            if module and module is late_hook:
                return response(environ, start_response)

            if late_hook:
                response = process_module(
                    late_hook,
                    response,
                    global_proxy.param_dict,
                    logger,
                )

            return response(environ, start_response)

        finally:
            logger.info(
                "%s %s %s %s | %s | request completed in %s ms",
                request.remote_addr,
                request.method,
                request.url,
                request.environ.get("SERVER_PROTOCOL", ""),
                response.status,
                round((time.time() - global_proxy.start_time) * 1000),
            )

            if app.wait_for_logs:
                app.log_queue.join()

    def test_client():
        return werkzeug.test.Client(app)

    app.logger = logger
    app.log_queue = log_queue
    app.wait_for_logs = False
    app.test_client = test_client
    app.global_proxy = global_proxy

    logger.debug("Plasma cylinder energized. Awaiting requests.")

    return app


def configure_logging(log_level, log_handler):
    log_queue = getattr(configure_logging, "log_queue", None)
    log_listener = getattr(configure_logging, "log_listener", None)

    if log_listener:
        log_listener.stop()

    log_queue = EvictQueue(log_queue_length)
    log_handler.setFormatter(log_formatter)

    log_listener = logging.handlers.QueueListener(log_queue, log_handler)
    log_listener.start()

    logger = logging.getLogger("cylinder")
    logger.propagate = False
    logger.setLevel(log_level)
    logger.handlers.clear()
    logger.addHandler(CustomQueueHandler(log_queue))

    setattr(configure_logging, "log_queue", log_queue)
    setattr(configure_logging, "log_listener", log_listener)

    return logger, log_queue, log_listener


def process_module(module, response, params, logger, shallow_request=False):
    params.update({"response": response})
    if not module:
        return response
    request = params["request"]
    request.shallow = shallow_request
    logger.debug("passing request to %s", module.__name__)
    start_time = time.time()
    try:
        response = validate_response(response, run_func_with_dict(params, module.main))
    except Exception as e:
        if isinstance(e, werkzeug.exceptions.HTTPException):
            raise e
        else:
            raise werkzeug.exceptions.InternalServerError(original_exception=e)
    ms = round((time.time() - start_time) * 1000)
    logger.debug("%s completed in %s ms", module.__name__, ms)
    return response


def replace_response(old_response, new_response):
    """Return new_response, carrying over what hooks and handlers had set up on old_response.

    The headers and cookies set on old_response are copied, and its call_on_close() callbacks will run
    when new_response is closed. Headers that describe old_response's body are left behind, and a header
    that new_response sets itself, such as the Location of a redirect, is not overridden.
    """
    # abort(response) raises an exception whose response is the one already in use
    if new_response is old_response:
        return new_response

    own_header_names = {name.lower() for name, _ in new_response.headers}
    for name, value in old_response.headers:
        is_cookie = name.lower() == "set-cookie"
        describes_old_body = werkzeug.http.is_entity_header(name)
        if is_cookie or (name.lower() not in own_header_names and not describes_old_body):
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
    if not path:
        return None
    spec = importlib.util.spec_from_file_location(path, path)
    dynamic_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dynamic_module)
    return dynamic_module


def get_http_error_handler(error_code):
    file_path, _ = find_processor([error_code])
    return get_module(file_path)


def get_processors(http_method):
    try:
        if http_method == "DEFAULT":
            raise ValueError('custom HTTP method "DEFAULT" is reserved')
        if not http_method.isalpha():
            raise ValueError("only alpha HTTP methods are supported")

        # HEAD is answered by the GET files unless a head-specific file exists at the same path.
        # werkzeug drops the response body of a HEAD request, so the GET files need no changes.
        methods = ["head", "get"] if http_method == "HEAD" else [http_method.lower()]

        early_hook_path, _ = find_processor([*(f"eh.{method}" for method in methods), "eh.default"])
        early_hook = get_module(early_hook_path)

        if http_method in ("GET", "HEAD") and is_static_file(global_proxy.search_paths[0]):
            processor = DirectFileServe
            page_depth = 0
        else:
            page_path, page_depth = find_processor([*(f"ex.{method}" for method in methods), "ex.default"])
            processor = get_module(page_path)

        if processor:
            global_proxy.param_dict["remainder"] = get_remainder(page_depth)

        late_hook_path, _ = find_processor([*(f"lh.{method}" for method in methods), "lh.default"])
        late_hook = get_module(late_hook_path)

        return (early_hook, processor, late_hook)

    except Exception as e:
        raise werkzeug.exceptions.InternalServerError(original_exception=e)


def is_static_file(path):
    """Return True if path is a file that may be served as-is."""
    url_parts = path.relative_to(global_proxy.search_paths[-1]).parts
    is_hidden = any(part.startswith(".") for part in url_parts)
    # also covers .pyc and .pyz, and leftover copies of source such as .py~ and .py.bak
    is_python = ".py" in path.name.lower()
    # .resolve() enforces case to match, as in find_processor()
    return not is_hidden and not is_python and os.path.isfile(path) and str(path.resolve()) == str(path)


def find_processor(suffix_list):
    """Return (file, depth) for the most specific match, where depth is its index in search_paths."""
    for depth, path in enumerate(global_proxy.search_paths):
        for suffix in suffix_list:
            potential_file = f"{path}.{suffix}.py"
            # pathlib .resolve() is here to handle the case-insensitivity of windows. Enforces case to match
            if (
                os.path.isfile(potential_file)
                and str(pathlib.Path(potential_file).resolve()) == potential_file
            ):
                return potential_file, depth
    return None, None


def get_remainder(depth):
    """Return the URL segments below search_paths[depth], in URL order."""
    unmatched_paths = list(global_proxy.search_paths)[:depth]
    return [path.name for path in reversed(unmatched_paths)]


def get_search_paths(site_path, url_path_str):
    url_path_str = url_path_str.replace("\\", "/")  # path traversal protection
    part_list = url_path_str.strip("/").split("/")
    results = deque()
    results.append(site_path)
    for part in part_list:
        # ".." is dropped as path traversal protection; "." because pathlib would discard it anyway
        if part and part != ".." and part != ".":
            # Built from a string, not with the "/" operator. On windows the operator reads a segment
            # such as "D:foo" as a path on another drive, and "C:foo" as plain "foo".
            results.insert(0, pathlib.Path(f"{results[0]}{os.sep}{part}"))
    return results


def run_func_with_dict(input_dict, func):
    """Call func, passing each of its positional parameters the value of the same name in input_dict."""
    positional_kinds = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    values = []
    # inspect.signature() sees through decorators that use functools.wraps
    for param in inspect.signature(func).parameters.values():
        if param.kind not in positional_kinds:
            continue
        if param.name in input_dict:
            values.append(input_dict[param.name])
        elif param.default is not param.empty:
            values.append(param.default)
        else:
            raise TypeError(
                f"{func.__name__}() in {func.__module__} asks for the parameter {param.name!r}, "
                f"which is not available. Available parameters: {', '.join(sorted(input_dict))}"
            )
    return func(*values)


# keyed by the encoding names that mimetypes.guess_type() returns
COMPRESSED_MIMETYPES = {
    "gzip": "application/gzip",
    "bzip2": "application/x-bzip2",
    "xz": "application/x-xz",
}


class DirectFileServe:
    @staticmethod
    def main(request, response):
        direct_path = global_proxy.search_paths[0]
        stat = os.stat(direct_path)
        mimetype, compression = mimetypes.guess_type(direct_path, strict=False)
        if compression:
            # The file is sent as it is stored, so it is described as the compressed file that it is.
            # Sending the inner type with a Content-Encoding would make a browser decompress it in
            # transit and save, for example, a tar file under a name that ends in .tar.gz
            mimetype = COMPRESSED_MIMETYPES.get(compression)
        response.mimetype = mimetype or "application/octet-stream"
        response.content_length = stat.st_size
        response.last_modified = stat.st_mtime
        response.set_etag(f"{stat.st_mtime_ns:x}-{stat.st_size:x}")
        # A browser must check with the server before reusing its copy, so that an edited file is never
        # shown stale. The check is cheap: an unchanged file is answered with a 304 and no body.
        response.cache_control.no_cache = True
        response.response = read_file_in_chunks(direct_path)
        # answers If-None-Match and If-Modified-Since with a 304, and Range with a 206 or a 416
        response.make_conditional(request, accept_ranges=True, complete_length=stat.st_size)
        return response


def read_file_in_chunks(file_path, chunk_size=16384):
    with open(file_path, "rb") as f:
        while True:
            data = f.read(chunk_size)
            if not data:
                break
            yield data


class CustomQueueHandler(logging.handlers.QueueHandler):
    # Extend QueueHandler to attach request context to record since
    # request context won't be available inside listener thread.

    def prepare(self, record):
        try:
            record.request_id = global_proxy.request_id
        except Exception:
            record.request_id = ""

        dt = datetime.fromtimestamp(record.created).astimezone()
        record.timestamp = dt.isoformat(timespec="microseconds")

        return record


class EvictQueue(queue.Queue):
    # drops oldest items when full
    def put(self, item, block=False, timeout=None):
        while True:
            try:
                super().put(item, block=False)
                return
            except queue.Full:
                _ = self.get_nowait()
                self.task_done()


class HTTPRedirect(werkzeug.exceptions.HTTPException):
    description = "/"  # set description to redirect URL destination
    name = "HTTPRedirect"


class RedirectMovedPermanently(HTTPRedirect):
    code = 301


class RedirectFound(HTTPRedirect):
    code = 302


class RedirectSeeOther(HTTPRedirect):
    code = 303


class RedirectTemporaryRedirect(HTTPRedirect):
    code = 307


class RedirectPermanentRedirect(HTTPRedirect):
    code = 308

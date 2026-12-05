import builtins
import concurrent.futures
import datetime
import email.utils
import functools
import gc
import importlib.machinery
import io
import itertools
import logging
import logging.handlers
import mimetypes
import os
import pathlib
import queue
import re
import sys
import threading
import time
import weakref
import wsgiref.handlers

import pytest
import werkzeug.exceptions
import werkzeug.test

import cylinder
from types import SimpleNamespace

# every test runs against the app of get_app() and against the app of get_asgi_app(): see conftest.py
pytestmark = pytest.mark.usefixtures("protocol")

HOME_PAGE = 'def main():\n    return "home"\n'
PAGE_THAT_SHOWS_REMAINDER = 'def main(remainder):\n    return "saw " + "/".join(remainder)\n'
PAGE_THAT_FAILS = "def main():\n    return 1 / 0\n"
SORRY_500_HANDLER = 'def main():\n    return "sorry"\n'
# Cylinder's own page handler for files, in the one line that the documentation gives for it
FILE_SERVER = "from cylinder import static_file as main\n"


def _tmp_site_client(tmp_path, caplog, extras=None, **options):
    """Return a client for the site named "site" in tmp_path, whose root handler is tmp_path/site.page.get.py.

    The log of the app goes to caplog, and options are passed to get_app().
    """

    def app_map_func(request):
        return tmp_path, "site", extras

    return cylinder.get_app(app_map_func, log_handler=caplog.handler, **options).test_client()


def _site_of(tmp_path, caplog, files, extras=None):
    """Return a client for a site made of the given files, as {path below tmp_path: source}."""
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return _tmp_site_client(tmp_path, caplog, extras)


def _hook(name, body="return response"):
    """Return the source of a hook that appends its name to the Ran header, then runs body."""
    return f'def main(request, response, abort):\n    response.headers.add("Ran", "{name}")\n    {body}\n'


def _status_and_allow(response):
    return response.status_code, response.headers.get("Allow")


def _wsgi_app_of(app):
    """Return what a WSGI server calls for an app: the app of get_app() itself, or what drives the app of
    get_asgi_app() in its test client."""
    return app.test_client().application


def _logged_request_ids(caplog):
    """Return the request ID on the line that each request so far was completed with."""
    return [record.request_id for record in caplog.records if "request completed" in record.getMessage()]


def test_request_id_is_read_from_the_header_that_get_app_is_told_of(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog, request_id_header="CF-Ray")
    caplog.clear()

    client.get("/", headers={"CF-Ray": "from-the-proxy"})

    # every line that the request logged has the ID, so that they can be found together
    assert len(caplog.records) > 1
    assert {record.request_id for record in caplog.records} == {"from-the-proxy"}


@pytest.mark.parametrize("request_id_header", [None, "CF-Ray"])
def test_request_id_is_made_for_a_request_that_brings_none(tmp_path, caplog, request_id_header):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog, request_id_header=request_id_header)

    # a header that get_app() was not told of is not read
    client.get("/", headers={"X-Request-ID": "not-asked-for"})

    (request_id,) = _logged_request_ids(caplog)
    assert re.fullmatch("req_[0-9A-F]{13}", request_id)


def test_request_ids_that_are_made_differ_when_the_clock_does_not_advance(tmp_path, caplog, monkeypatch):
    # two requests can read the same time: threads share the clock, and on windows it can be coarse
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog)
    monkeypatch.setattr(time, "time", lambda: 1_800_000_000.0)

    for _ in range(100):
        client.get("/")

    assert len(set(_logged_request_ids(caplog))) == 100


def test_request_id_is_passed_to_app_map_and_to_each_file_that_asks_for_it(tmp_path, caplog):
    tells = 'def main(response, request_id):\n    response.headers.add("Saw", request_id)\n    return response\n'
    for name in ("site.hook.early.py", "site.page.get.py", "site.hook.late.py"):
        (tmp_path / name).write_text(tells)

    def app_map_func(response, request_id):
        response.headers.add("Saw", request_id)
        return tmp_path, "site"

    response = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client().get("/")

    # the ID that the log lines of the request carry, so that what a visitor quotes can be found
    (request_id,) = _logged_request_ids(caplog)
    assert response.headers.getlist("Saw") == [request_id] * 4


def test_streamed_body_and_cleanup_log_under_the_id_of_their_request(tmp_path, caplog):
    page = (
        "def main(response, logger):\n"
        "    def body():\n"
        '        logger.info("streaming")\n'
        '        yield "streamed"\n'
        '    response.call_on_close(lambda: logger.info("cleaning up"))\n'
        "    response.response = body()\n"
        "    return response\n"
    )
    client = _site_of(tmp_path, caplog, {"site.page.get.py": page})

    # both run after app() has returned, as a server sends the body and then closes it
    response = client.get("/")
    assert response.text == "streamed"
    response.close()

    (request_id,) = _logged_request_ids(caplog)
    ids = {record.getMessage(): record.request_id for record in caplog.records}
    assert ids["streaming"] == ids["cleaning up"] == request_id


def test_500_handler_from_the_operations_guide_tells_the_visitor_the_request_id(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": PAGE_THAT_FAILS,
        "site.500.py": 'def main(request_id):\n    return f"Something went wrong. To report it, quote {request_id}."\n',
    })

    response = client.get("/")

    (request_id,) = _logged_request_ids(caplog)
    assert (response.status_code, response.text) == (500, f"Something went wrong. To report it, quote {request_id}.")


def test_app_map_that_cannot_be_called_is_refused_when_the_app_is_made():
    with pytest.raises(ValueError, match="app_map must be a function"):
        cylinder.get_app("app_map")


def test_options_of_get_app_are_passed_by_name():
    # so that an option can be added, or the options put in another order, without breaking an app
    with pytest.raises(TypeError, match="positional argument"):
        cylinder.get_app(lambda: ("test_sites", "minimum_site"), logging.INFO)


def test_what_app_map_returns_is_passed_to_every_hook_and_handler_of_the_request(tmp_path, caplog):
    visits = []
    visit = 'def main(response, visits):\n    visits.append("{}")\n    return response\n'
    files = {
        "site.hook.early.py": visit.format("early hook"),
        "site.page.get.py": visit.format("page"),
        "site.404.py": visit.format("error handler"),
        "site.hook.late.py": visit.format("late hook"),
    }
    client = _site_of(tmp_path, caplog, files, extras={"visits": visits})

    client.get("/")
    client.get("/missing")

    # the object itself is passed, and not a copy of it for each file
    assert visits == ["early hook", "page", "late hook", "early hook", "error handler", "late hook"]


class _LinesAndTheirThreads(logging.Handler):
    """A log handler that keeps each line it is given, with the thread that gave it, and the thread that logged it."""

    def __init__(self):
        super().__init__()
        self.written = []
        self.logged_by = []

    def emit(self, record):
        self.written.append((threading.get_ident(), self.format(record)))
        self.logged_by.append(record.thread)


def test_log_lines_of_a_request_are_written_by_the_request(protocol):
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    client = cylinder.get_app(app_map_func, log_handler=handler).test_client()

    client.get("/")

    # nothing is waited for: the lines are there, and each was written by the thread that logged it
    assert [thread for thread, line in handler.written] == handler.logged_by
    assert "request completed" in handler.written[-1][1]
    # Cylinder's own lines are logged by the thread that asked, and so is the line of the page under WSGI.
    # Under ASGI a sync page runs on a worker thread, and logs from there.
    page_threads = {thread for thread, line in handler.written if "it worked!" in line}
    assert {thread for thread, line in handler.written if "it worked!" not in line} == {threading.get_ident()}
    assert (page_threads == {threading.get_ident()}) == (protocol == "wsgi")


def test_log_goes_to_standard_error_by_default(capsys):
    def app_map_func(request):
        return "test_sites", "minimum_site"

    cylinder.get_app(app_map_func).test_client().get("/")

    assert "request completed" in capsys.readouterr().err


def test_slow_log_handler_can_be_given_a_thread_of_its_own_as_operations_shows():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    slow_handler = _LinesAndTheirThreads()
    log_queue = queue.SimpleQueue()
    listener = logging.handlers.QueueListener(log_queue, slow_handler)
    listener.start()
    app = cylinder.get_app(app_map_func, log_handler=logging.handlers.QueueHandler(log_queue))

    app.test_client().get("/")
    listener.stop()  # writes what is still waiting

    (thread, line) = slow_handler.written[-1]
    assert thread != threading.get_ident()
    # the line was put together before it went onto the queue, with the fields that Cylinder adds
    assert re.fullmatch(r"INFO \S+ cylinder\.py:\d+ req_[0-9A-F]{13}\n    .* request completed in \d+ ms\n", line)


def test_log_handler_with_a_formatter_of_its_own_keeps_it():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    handler.setFormatter(logging.Formatter("%(levelname)s|%(request_id)s|%(timestamp)s|%(message)s"))
    app = cylinder.get_app(app_map_func, log_handler=handler)

    app.test_client().get("/")

    # the format is the handler's, and the fields that Cylinder adds to a record are there for it to use
    timestamp = r"\d{4}-\d\d-\d\dT[\d:.]+[+-]\d\d:\d\d"
    line = handler.written[-1][1]
    assert re.fullmatch(rf"INFO\|req_[0-9A-F]{{13}}\|{timestamp}\|.* request completed in \d+ ms", line)


def test_record_of_a_logger_beneath_the_apps_own_is_written_with_the_request_fields():
    def app_map_func(request, logger):
        # each of these is handed to the handler of the app's logger, and none of them passes through it
        logger.getChild("billing").info("from a child")
        logging.getLogger("cylinder.reports").info("from a logger named beneath it")
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    cylinder.get_app(app_map_func, log_handler=handler).test_client().get("/")

    lines = [line for thread, line in handler.written]
    for message in ("from a child", "from a logger named beneath it"):
        (line,) = [line for line in lines if message in line]
        assert re.fullmatch(rf"INFO \S+ cylinder_test\.py:\d+ req_[0-9A-F]{{13}}\n    {message}\n", line)


# A Host that werkzeug cannot make a URL of: request.url raises for each, and any client can send one.
HOSTS_THAT_ARE_NOT_ONE = ["[1:2:3:4:5:6:7:8:9]", "[::1.2.3.999]", "xn--a", "xn--"]


@pytest.mark.parametrize("host", HOSTS_THAT_ARE_NOT_ONE)
def test_request_with_a_host_that_is_not_one_is_answered_and_logged(host):
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    app = cylinder.get_app(app_map_func, log_handler=handler)
    environ = werkzeug.test.EnvironBuilder(headers={"Host": host}).get_environ()

    # The app is called as a server calls it, and the exception that request.url raises does not reach
    # the caller. Werkzeug's test client reads the URL itself before it calls the app, and raises.
    body, status, headers = werkzeug.test.run_wsgi_app(_wsgi_app_of(app), environ)

    assert status == "200 OK"
    assert "| 200 OK | request completed" in handler.written[-1][1]


def test_url_of_a_request_is_logged_in_ascii():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    client = cylinder.get_app(app_map_func, log_handler=handler).test_client()

    # a snowman, and U+2028, which some programs take for the end of a line
    client.get("/%C3%A9/%E2%80%A8?q=%E2%98%83&next=/a%20b")

    line = handler.written[-1][1]
    # a log file may be in an encoding that cannot hold what a client chose, and would lose the line
    assert line.isascii()
    assert " GET http://localhost/%C3%A9/%E2%80%A8?q=%E2%98%83&next=/a%20b " in line


def test_method_of_a_request_is_logged_in_ascii():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    client = cylinder.get_app(app_map_func, log_handler=handler).test_client()

    # an escape sequence that a terminal acts on, and a letter that is not ASCII: a development server, and
    # wsgiref, pass either on as the client sent it
    client.open("/", method="GET\x1b[2J")
    client.open("/", method="G\xc9T")

    lines = [line for _, line in handler.written if "request completed" in line]
    assert all(line.isascii() for line in lines)
    assert " GET%1B%5B2J http://localhost/ " in lines[0]
    assert " G%C3%89T http://localhost/ " in lines[1]


def test_log_handler_of_the_latest_get_app_takes_the_place_of_the_one_before():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    first, latest = _LinesAndTheirThreads(), _LinesAndTheirThreads()
    cylinder.get_app(app_map_func, log_handler=first)
    first.written.clear()  # the line that get_app() logs itself
    app = cylinder.get_app(app_map_func, log_handler=latest)

    app.test_client().get("/")

    # every app logs through the one logger named "cylinder", and that logger writes to one handler
    assert app.logger is logging.getLogger("cylinder")
    assert first.written == []
    assert "request completed" in latest.written[-1][1]


def test_records_reach_the_root_logger_only_where_operations_shows_how(monkeypatch):
    def app_map_func(request, logger):
        logger.getChild("billing").info("from a child")
        return "test_sites", "minimum_site"

    # A handler of the root logger, as waitress.serve() puts there. It is a new one: caplog's lasts for the
    # whole session, and a test that passed it to get_app() has given it Cylinder's filter.
    on_root = logging.handlers.BufferingHandler(capacity=100)
    monkeypatch.setattr(logging.getLogger(), "handlers", [on_root])
    cylinder.get_app(app_map_func, log_handler=_LinesAndTheirThreads()).test_client().get("/")
    assert on_root.buffer == []

    app = cylinder.get_app(app_map_func, log_handler=logging.NullHandler())
    # as the guide does it, and put back afterwards
    monkeypatch.setattr(logging.getLogger("cylinder"), "propagate", True)
    app.test_client().get("/")

    (completed,) = [record for record in on_root.buffer if "request completed" in record.getMessage()]
    assert completed.request_id.startswith("req_")
    # a record of a logger beneath it gets the fields from Cylinder's handler, which writes nothing here
    (child,) = [record for record in on_root.buffer if record.getMessage() == "from a child"]
    assert not hasattr(child, "request_id")


def test_version_is_the_number_alone_as_the_package_metadata_has_it():
    # with no "v" before it: that belongs to the tag of a release, and pip shows the number
    assert re.fullmatch(r"\d+\.\d+\.\d+", cylinder.__version__)


def test_app_has_the_attributes_that_the_reference_lists_and_no_others(caplog):
    app = cylinder.get_app(lambda request: ("test_sites", "minimum_site"), log_handler=caplog.handler)
    reference = (pathlib.Path(__file__).parent.parent / "docs-src" / "reference.md").read_text(encoding="utf-8")

    # anything else on the app is something that code could come to rely on, with nothing said about it
    assert sorted(vars(app)) == sorted(re.findall(r"^\| `app\.(\w+)", reference, re.M))


def test_line_logged_outside_a_request_has_no_request_id():
    def app_map_func(request):
        return "test_sites", "minimum_site"

    handler = _LinesAndTheirThreads()
    app = cylinder.get_app(app_map_func, log_handler=handler)

    # a new thread has served no request
    thread = threading.Thread(target=app.logger.info, args=("outside",))
    thread.start()
    thread.join()

    assert re.fullmatch(r"INFO \S+ threading\.py:\d+ \n    outside\n", handler.written[-1][1])


def test_remainder_empty_on_exact_match(remainder_site_client):
    response = remainder_site_client.get("/users")
    assert response.status_code == 200
    assert response.get_json(force=True) == []


def test_remainder_holds_segments_below_the_handler(remainder_site_client):
    response = remainder_site_client.get("/users/123/orders")
    assert response.get_json(force=True) == ["123", "orders"]


def test_remainder_is_relative_to_the_handler_not_the_url_depth(remainder_site_client):
    # the site root handler is one level shallower than users.page.get.py
    response = remainder_site_client.get("/other/123")
    assert response.get_json(force=True) == ["other", "123"]
    response = remainder_site_client.get("/")
    assert response.get_json(force=True) == []


def test_remainder_ignores_empty_and_parent_segments(remainder_site_client):
    # no page serves a URL spelled like this, and the error handler sees it without what names nothing
    response = remainder_site_client.get("/users//123/../")
    assert response.status_code == 404
    assert response.get_json(force=True) == {"error_handler_saw": ["users", "123"]}


def test_remainder_in_hooks_matches_the_page_handler(remainder_site_client):
    # the hooks live at the site root, but see the remainder of users.page.get.py
    response = remainder_site_client.get("/users/123")
    assert response.headers["Early-Hook-Remainder"] == '["123"]'
    assert response.headers["Late-Hook-Remainder"] == '["123"]'


def test_remainder_empty_for_static_file(remainder_site_client):
    response = remainder_site_client.get("/users/static.txt")
    assert response.data.strip() == b"static file"
    assert response.headers["Late-Hook-Remainder"] == "[]"


def test_remainder_in_error_handler_matches_the_page_handler(remainder_site_client):
    response = remainder_site_client.delete("/users/123")
    assert response.status_code == 404
    assert response.get_json(force=True) == {"error_handler_saw": ["123"]}


def test_remainder_is_whole_path_when_no_page_handler_matches(remainder_site_client):
    response = remainder_site_client.post("/users/123")
    assert (response.status_code, response.headers["Allow"]) == (405, "DELETE, GET, HEAD")
    assert response.get_json(force=True) == {"error_handler_saw": ["users", "123"]}


def test_remainder_ignores_current_dir_segments(remainder_site_client):
    response = remainder_site_client.post("/./users/./123")
    assert response.status_code == 404
    assert response.get_json(force=True) == {"error_handler_saw": ["users", "123"]}


def test_head_falls_back_to_get_handler_without_body(head_site_client):
    get_response = head_site_client.get("/")
    head_response = head_site_client.head("/")
    assert head_response.status_code == 200
    assert head_response.headers["Page"] == "root-get"
    assert head_response.data == b""
    assert head_response.headers["Content-Length"] == get_response.headers["Content-Length"]


def test_hooks_run_for_a_head_request(head_site_client):
    response = head_site_client.head("/")
    assert response.headers["Early-Hook"] == "root"
    assert response.headers["Late-Hook"] == "root"


def test_head_handler_wins_over_get_at_the_same_path(head_site_client):
    response = head_site_client.head("/custom")
    assert response.headers["Page"] == "custom-head"
    # the hook at /custom ran after the one at the site root
    assert response.headers["Early-Hook"] == "custom"
    assert response.data == b""
    assert head_site_client.get("/custom").headers["Page"] == "custom-get"


def test_head_prefers_more_specific_get_over_less_specific_head(head_site_client):
    response = head_site_client.head("/custom/deep")
    assert response.headers["Page"] == "deep-get"


def test_head_prefers_get_over_default_at_the_same_path(head_site_client):
    assert head_site_client.head("/both").headers["Page"] == "both-get"
    assert head_site_client.put("/both").headers["Page"] == "both-default"


def test_head_uses_default_when_it_is_more_specific_than_get(head_site_client):
    response = head_site_client.head("/only_default")
    assert response.headers["Page"] == "only-default"
    assert response.data == b""


def test_head_static_file(head_site_client):
    get_response = head_site_client.get("/static.txt")
    head_response = head_site_client.head("/static.txt")
    assert head_response.status_code == 200
    assert head_response.data == b""
    assert head_response.headers["Content-Type"] == get_response.headers["Content-Type"]
    assert head_response.headers["Content-Length"] == get_response.headers["Content-Length"]
    assert head_response.headers["Late-Hook"] == "root"


def _get_and_close(close_site, path):
    response = close_site.client.get(path)
    # A WSGI server closes the response once it has sent it, and the callback waits for that. ASGI has no such
    # step: the callback runs once the body has been sent, which the test client of an ASGI app does before it
    # returns.
    assert close_site.closed == ([] if close_site.protocol == "wsgi" else [path])
    response.close()
    return response


def test_call_on_close_runs_after_normal_response(close_site):
    assert _get_and_close(close_site, "/").status_code == 200
    assert close_site.closed == ["/"]


def test_call_on_close_runs_after_abort(close_site):
    assert _get_and_close(close_site, "/missing").status_code == 404
    assert close_site.closed == ["/missing"]


def test_call_on_close_runs_after_redirect(close_site):
    assert _get_and_close(close_site, "/redirect").status_code == 302
    assert close_site.closed == ["/redirect"]


def test_call_on_close_runs_after_uncaught_exception(close_site):
    assert _get_and_close(close_site, "/exception").status_code == 500
    assert close_site.closed == ["/exception"]


def test_call_on_close_runs_after_exception_in_error_handler(close_site):
    assert _get_and_close(close_site, "/teapot").status_code == 500
    assert close_site.closed == ["/teapot"]


def test_call_on_close_runs_once_when_aborting_with_the_response_itself(close_site):
    assert _get_and_close(close_site, "/abort_response").status_code == 409
    assert close_site.closed == ["/abort_response"]


@pytest.mark.parametrize("page, status", [
    ('def main(checkout):\n    connection = checkout()\n    raise RuntimeError("the query failed")\n', 500),
    ('async def main(checkout):\n    connection = checkout()\n    raise RuntimeError("the query failed")\n', 500),
    ("async def main(checkout, abort):\n    connection = checkout()\n    abort(404)\n", 404),
    (
        "import asyncio\n\nasync def main(checkout):\n    connection = checkout()\n"
        "    task = asyncio.create_task(asyncio.sleep(10))\n    task.cancel()\n    await task\n",
        500,
    ),
], ids=[
    "a plain page that fails",
    "an async page that fails",
    "an async page that aborts",
    "an async page that awaits a task which it cancelled",
])
def test_request_that_fails_lets_go_of_what_its_handler_held(tmp_path, caplog, page, status):
    # A connection goes back to its pool when nothing refers to it. An exception refers to the frames of the
    # code that raised it, so a request that kept its exception would keep the connection out of the pool
    # until the garbage collector ran: in an outage, where every request fails, the pool runs dry. Under
    # get_app() an async page kept it so: the task that the runner made for its coroutine kept what it raised,
    # an abort() too, and the frames of the event loop that ran the task are among those of the exception.
    class Connection:
        """Stands in for a connection from a pool."""

    held = []

    def checkout():
        connection = Connection()
        held.append(weakref.ref(connection))
        return connection

    client = _site_of(tmp_path, caplog, {"site.page.get.py": page}, extras={"checkout": checkout})
    gc.disable()
    try:
        assert client.get("/").status_code == status
        assert [ref() for ref in held] == [None]
    finally:
        gc.enable()


@pytest.mark.parametrize("name", ["main.py", "game/__init__.py", "game/board.PY", "module.pyc", "notes.py.bak"])
def test_python_file_beneath_a_file_server_is_sent_like_any_other_file(tmp_path, caplog, name):
    # a page that runs python in the browser asks for its scripts and modules by their names
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": FILE_SERVER, f"site/{name}": "print('hello')"})
    response = client.get(f"/{name}")
    assert (response.status_code, response.text) == (200, "print('hello')")


HANDLER_FILE_NAMES = [
    "users.page.get.py",
    "users.page.default.py",
    "docs.tree.get.py",
    "admin.hook.early.py",
    "admin.hook.late.py",
    "admin.404.py",
    # a name in another letter case is not the name of a handler file, and may have been meant as one
    "report.page.Get.py",
    "ADMIN.HOOK.EARLY.PY",
    # a copy that an editor or a tool left of a handler file has the same code in it
    "admin.hook.early.py~",
    "users.page.get.py.bak",
    "users.page.get.pyc",
    # and so has a copy that is named before the ".py", as a file manager and a hand name one
    "admin.hook.early - Copy.py",
    "admin.404 - Copy.py",
    "users.page.get - Copy.py",
    "Copy of users.page.get.py",
    "admin.hook.late.bak.py",
    "admin.hook.early_old.py",
    "admin.404.old.py",
    "docs.tree.get.old.py",
]


@pytest.mark.parametrize("name", ["about.page.html", "site.tree.txt", "photo.2024.jpg", "notes.404.txt", "hook.early.md"])
def test_file_with_a_word_of_a_handler_file_in_its_name_and_no_python_after_it_is_sent(tmp_path, caplog, name):
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": FILE_SERVER, f"site/{name}": "hello"})

    assert client.get(f"/{name}").text == "hello"


@pytest.mark.parametrize("name", HANDLER_FILE_NAMES)
def test_handler_file_beneath_a_file_server_is_never_sent(tmp_path, caplog, name):
    # The file server at the root of a site serves every file in it. The code that runs in the site is
    # not one of them, in the directory of the site or in one below.
    files = {"site.tree.get.py": FILE_SERVER, f"site/{name}": "SECRET = 1\n", f"site/deep/{name}": "SECRET = 1\n"}
    client = _site_of(tmp_path, caplog, files)

    for url in (f"/{name}", f"/deep/{name}"):
        response = client.get(url)
        assert response.status_code == 404, url
        assert b"SECRET" not in response.data


def test_decorated_handler_receives_its_parameters(inject_site_client):
    response = inject_site_client.get("/some/path")
    assert response.status_code == 200
    assert response.data == b"path is /some/path"
    assert response.headers["Decorated"] == "yes"


# The annotation in each of these cannot be run, as one cannot that names a type which only a type checker
# imports. Reading the parameters of main() must not run it, whatever main is.
PAGES_WITH_AN_ANNOTATION_THAT_CANNOT_BE_RUN = {
    "function": "def main(request: NoSuchType):\n    return request.path\n",
    "decorated function": """\
import functools


def decorate(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        return func(*args, **kwargs)

    return wrapper


@decorate
def main(request: NoSuchType):
    return request.path
""",
    "method": "class Page:\n    def show(self, request: NoSuchType):\n        return request.path\n\n\nmain = Page().show\n",
    "object": "class Page:\n    def __call__(self, request: NoSuchType):\n        return request.path\n\n\nmain = Page()\n",
    "partial": (
        "import functools\n\n\ndef show(request: NoSuchType):\n    return request.path\n\n\nmain = functools.partial(show)\n"
    ),
}


@pytest.mark.skipif(sys.version_info < (3, 14), reason="an older python runs an annotation where it is written")
@pytest.mark.parametrize("form", PAGES_WITH_AN_ANNOTATION_THAT_CANNOT_BE_RUN)
def test_annotation_that_cannot_be_run_does_not_stop_a_handler(tmp_path, caplog, form):
    (tmp_path / "site.page.get.py").write_text(PAGES_WITH_AN_ANNOTATION_THAT_CANNOT_BE_RUN[form])

    assert _tmp_site_client(tmp_path, caplog).get("/").text == "/"


def test_unknown_parameter_is_an_error_naming_the_parameter(inject_site_client):
    response = inject_site_client.get("/unknown")
    assert response.status_code == 500
    assert b"'req'" in response.data
    assert b"unknown.page.get.py asks for the parameter" in response.data
    # the message lists what could have been asked for
    assert b"Available parameters: abort, e, logger, remainder, request, request_id, response" in response.data


def test_unknown_parameter_with_a_default_keeps_its_default(inject_site_client):
    response = inject_site_client.get("/optional")
    assert response.status_code == 200
    assert response.data == b"fallback"


def test_e_is_none_when_no_exception_was_raised(inject_site_client):
    response = inject_site_client.get("/no_exception")
    assert response.status_code == 200
    assert response.data == b"None"


@pytest.mark.parametrize("form", ["function", "partial"])
def test_unknown_parameter_in_app_map_is_an_error(caplog, form):
    def app_map_func(request, remainder):
        return "test_sites", "inject_site"

    # a partial has no name of its own, and the error needs none
    app_map = {"function": app_map_func, "partial": functools.partial(app_map_func)}[form]
    app = cylinder.get_app(app_map, log_level=logging.DEBUG, log_handler=caplog.handler)
    response = app.test_client().get("/")
    assert response.status_code == 500
    assert "app_map() asks for the parameter 'remainder'" in caplog.text


# Cylinder cannot call main() in these either, so each file makes the call that runs its last line itself:
# every line of a handler file that a test writes has to run, or the suite is short of full coverage.
PAGES_THAT_ARE_NOT_FUNCTIONS_AND_ASK_FOR_TOO_MUCH = {
    "partial": (
        "import functools\n\n\ndef show(no_such_parameter):\n    return no_such_parameter\n\n\n"
        "main = functools.partial(show)\nshow(None)\n"
    ),
    "object": (
        "class Page:\n    def __call__(self, no_such_parameter):\n        return no_such_parameter\n\n\n"
        "main = Page()\nmain(None)\n"
    ),
}


@pytest.mark.parametrize("form", PAGES_THAT_ARE_NOT_FUNCTIONS_AND_ASK_FOR_TOO_MUCH)
def test_unknown_parameter_error_does_not_need_main_to_be_a_function(tmp_path, caplog, form):
    (tmp_path / "site.page.get.py").write_text(PAGES_THAT_ARE_NOT_FUNCTIONS_AND_ASK_FOR_TOO_MUCH[form])
    path = tmp_path.resolve() / "site.page.get.py"

    assert _tmp_site_client(tmp_path, caplog).get("/").status_code == 500
    assert f"{path} asks for the parameter 'no_such_parameter'" in caplog.text


def test_parameters_that_take_what_is_left_over_are_passed_nothing(inject_site_client):
    response = inject_site_client.get("/variadic")
    assert response.status_code == 200
    assert response.data == b"() keyword-default {}"


def test_parameter_after_a_star_is_passed_by_name(tmp_path, caplog):
    # a parameter after "*" can only be passed by name; one with a default keeps it if nothing has its name
    (tmp_path / "site.page.get.py").write_text(
        'def main(response, *, request, greeting="hello", logger=None):\n'
        '    return f"{greeting} {request.path} {logger.name}"\n'
    )
    assert _tmp_site_client(tmp_path, caplog).get("/").text == "hello / cylinder"


def test_positional_only_parameter_and_one_that_an_inner_function_uses_are_injected(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(
        'def main(request, /, response, greeting="hello"):\n'
        "    def path():\n"
        "        return request.path\n"
        "\n"
        '    return f"{greeting} {path()} {type(response).__name__}"\n'
    )

    assert _tmp_site_client(tmp_path, caplog).get("/").text == "hello / Response"


def test_decorator_without_functools_wraps_hides_the_parameters(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(
        "def plain(func):\n"
        "    def wrapper(*args, **kwargs):\n"
        "        return func(*args, **kwargs)\n"
        "\n"
        "    return wrapper\n"
        "\n"
        "\n"
        "@plain\n"
        'def main(response="nothing was passed in"):\n'
        "    return str(response)\n"
    )

    # what Cylinder sees is the wrapper, which has no parameter with a name to pass anything in by
    assert _tmp_site_client(tmp_path, caplog).get("/").text == "nothing was passed in"


def test_handler_with_a_signature_of_its_own_is_passed_what_the_signature_asks_for(tmp_path, caplog):
    # a decorator that changes the parameters of what it wraps says so with __signature__
    (tmp_path / "site.page.get.py").write_text(
        "import inspect\n"
        "\n"
        "\n"
        "def main(*args):\n"
        '    return f"{len(args)} passed in, and it is a {type(args[0]).__name__}"\n'
        "\n"
        "\n"
        'request = inspect.Parameter("request", inspect.Parameter.POSITIONAL_OR_KEYWORD)\n'
        "main.__signature__ = inspect.Signature([request])\n"
    )

    assert _tmp_site_client(tmp_path, caplog).get("/").text == "1 passed in, and it is a Request"


def test_parameter_after_one_that_keeps_its_default_is_passed_its_own_value(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(
        'def main(greeting="hello", request=None):\n    return f"{greeting} {request.path}"\n'
    )

    # values are passed by position, so the default has to be passed too, to keep the request in its place
    assert _tmp_site_client(tmp_path, caplog).get("/").text == "hello /"


class _SiteChooser:
    """Something that chooses the site for a request, to make an app_map of in more than one form."""

    def __init__(self, site_dir):
        self.site_dir = site_dir

    def __call__(self, request):
        return self.site_dir, "site", {"asked_for": request.path}

    def choose(self, request, site_name="site"):
        return self.site_dir, site_name, {"asked_for": request.path}


@pytest.mark.parametrize("form", ["object", "method", "partial"])
def test_app_map_that_is_not_a_plain_function_is_passed_its_parameters(tmp_path, caplog, form):
    (tmp_path / "site.page.get.py").write_text("def main(asked_for):\n    return asked_for\n")
    chooser = _SiteChooser(tmp_path)
    # the partial has its site_name already, and the request is still passed in by its name
    app_map = {"object": chooser, "method": chooser.choose, "partial": functools.partial(chooser.choose, site_name="site")}[form]

    assert cylinder.get_app(app_map, log_handler=caplog.handler).test_client().get("/").text == "/"


def test_returning_str_sets_the_body(return_site_client):
    response = return_site_client.get("/")
    assert response.status_code == 200
    assert response.data == b"text body"
    assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert response.headers["Content-Length"] == "9"


def test_returning_bytes_sets_the_body(return_site_client):
    response = return_site_client.get("/bytes")
    assert response.status_code == 200
    assert response.data == b"bytes body"


def test_returning_str_keeps_what_was_set_on_the_response(return_site_client):
    response = return_site_client.get("/html")
    assert response.status_code == 201
    assert response.data == b"<p>html body</p>"
    assert response.headers["Content-Type"] == "text/html; charset=utf-8"


def test_early_hook_returning_str_sets_the_body(return_site_client):
    response = return_site_client.get("/hooked")
    assert response.status_code == 200
    assert response.data == b"from early hook"
    assert response.headers["Early-Hook"] == "ran"


def test_late_hook_returning_str_replaces_the_body(return_site_client):
    response = return_site_client.get("/late")
    assert response.status_code == 200
    assert response.data == b"from late hook"


def test_error_handler_returning_str_keeps_the_status(return_site_client):
    response = return_site_client.get("/missing")
    assert response.status_code == 404
    assert response.data == b"custom not found"


@pytest.mark.parametrize(("file", "returned", "got"), [
    ("site.hook.early.py", "123", "got int"),
    # what a handler returns when its last line is not "return response"
    ("site.page.get.py", "None", "got NoneType"),
    ("site.hook.late.py", '{"not": "a response"}', "got dict"),
    ("site.404.py", "e.get_response()", "got a different Response"),
])
def test_returning_anything_else_is_an_error_and_the_log_says_what_was_returned(tmp_path, caplog, file, returned, got):
    client = _site_of(tmp_path, caplog, {file: f"def main(e):\n    return {returned}\n"})

    assert client.get("/").status_code == 500
    assert f"must return the response passed in, or a str or bytes to use as its body; {got}" in caplog.text


def test_headers_and_cookies_set_before_abort_are_kept(carry_site_client):
    response = carry_site_client.get("/missing")
    assert response.status_code == 404
    assert response.headers["X-Early"] == "kept"
    assert response.headers["X-Page"] == "kept"
    cookies = response.headers.getlist("Set-Cookie")
    assert [cookie.split("=")[0] for cookie in cookies] == ["session_id", "second"]


def test_headers_describing_the_discarded_body_are_not_kept(carry_site_client):
    response = carry_site_client.get("/missing")
    # the error's own type, once: the "application/json" that the page set went with its body
    assert response.headers.getlist("Content-Type") == ["text/html; charset=utf-8"]
    assert int(response.headers["Content-Length"]) == len(response.data)
    assert b"thrown away" not in response.data


def test_headers_and_cookies_set_before_redirect_are_kept(carry_site_client):
    response = carry_site_client.get("/redirect")
    assert response.status_code == 302
    assert response.headers["X-Early"] == "kept"
    assert response.headers.getlist("Set-Cookie")[0].startswith("session_id=abc")


def test_the_replacement_response_wins_a_header_it_sets_itself(carry_site_client):
    response = carry_site_client.get("/redirect")
    assert response.headers.getlist("Location") == ["/right"]


def test_headers_set_before_uncaught_exception_are_kept(carry_site_client):
    response = carry_site_client.get("/exception")
    assert response.status_code == 500
    assert response.headers["X-Early"] == "kept"
    assert response.headers["X-Page"] == "kept"


def test_headers_are_kept_through_a_failing_error_handler(carry_site_client):
    response = carry_site_client.get("/teapot")
    assert response.status_code == 500
    assert response.headers.getlist("X-Page") == ["kept"]
    assert len(response.headers.getlist("Set-Cookie")) == 1


PAGE_THAT_SETS_A_HEADER_AND_ABORTS = (
    "def main(request, response, abort):\n"
    '    response.headers[request.args["name"]] = "of-the-page"\n'
    "    abort(403)\n"
)


@pytest.mark.parametrize("header", [
    # the ten that HTTP once called entity headers
    "Allow", "Content-Encoding", "Content-Language", "Content-Length", "Content-Location", "Content-MD5",
    "Content-Range", "Content-Type", "Expires", "Last-Modified",
    # and three more that belong to the response they were set on
    "Location", "ETag", "Accept-Ranges",
    # with this one a browser saves the error page as a file, under the name of the download
    "Content-Disposition",
    # a client checks the body against these, and the error has another body
    "Content-Digest", "Repr-Digest", "Digest",
    # these tell a proxy to send a file in place of the body, so a file that was refused would still be sent
    "X-Accel-Redirect", "X-Sendfile",
])
def test_header_that_belongs_to_the_replaced_response_is_left_behind(tmp_path, caplog, header):
    client = _site_of(tmp_path, caplog, {"site.page.get.py": PAGE_THAT_SETS_A_HEADER_AND_ABORTS})

    # a header is the same header in any letter case
    for name in (header, header.lower(), header.upper()):
        response = client.get("/", query_string={"name": name})

        assert response.status_code == 403
        # the error has a Content-Type and a Content-Length of its own, and none of the others
        assert "of-the-page" not in response.headers.getlist(header), name


@pytest.mark.parametrize("header", [
    "Content-Security-Policy", "X-Request-ID", "Cache-Control",
    # set before an abort, these two are meant for the error
    "WWW-Authenticate", "Retry-After",
])
def test_any_other_header_is_carried_over_to_the_error(tmp_path, caplog, header):
    client = _site_of(tmp_path, caplog, {"site.page.get.py": PAGE_THAT_SETS_A_HEADER_AND_ABORTS})

    assert client.get("/", query_string={"name": header}).headers.getlist(header) == ["of-the-page"]


def test_error_for_a_download_that_a_late_hook_refuses_is_not_saved_as_the_file(tmp_path, caplog):
    download = (
        "def main(response):\n"
        "    response.headers[\"Content-Disposition\"] = 'attachment; filename=\"report.pdf\"'\n"
        '    return "the report"\n'
    )
    files = {"site.page.get.py": download, "site.hook.late.py": "def main(abort):\n    abort(403)\n"}

    response = _site_of(tmp_path, caplog, files).get("/")

    assert response.status_code == 403
    assert "the report" not in response.text
    assert "Content-Disposition" not in response.headers


def test_cookie_is_kept_beside_one_that_the_replacement_sets_itself(tmp_path, caplog):
    page = (
        "from werkzeug.wrappers import Response\n\n"
        "def main(response, abort):\n"
        '    response.set_cookie("of_the_page", "1")\n'
        '    refusal = Response("no", 403)\n'
        '    refusal.set_cookie("of_the_refusal", "2")\n'
        "    abort(refusal)\n"
    )

    response = _site_of(tmp_path, caplog, {"site.page.get.py": page}).get("/")

    assert response.status_code == 403
    cookies = [cookie.split("=")[0] for cookie in response.headers.getlist("Set-Cookie")]
    assert cookies == ["of_the_refusal", "of_the_page"]


def test_drive_letter_segment_is_an_ordinary_segment(remainder_site_client):
    # on windows, pathlib treats "D:foo" as a path on another drive when it is joined to a path
    response = remainder_site_client.get("/users/D:foo")
    assert response.status_code == 200
    assert response.get_json(force=True) == ["D:foo"]


def test_same_drive_letter_segment_is_not_an_alias(remainder_site_client):
    # on windows, joining "C:users" to a path on drive C gave the same result as joining "users"
    drive = pathlib.Path.cwd().drive or "C:"
    response = remainder_site_client.get(f"/{drive}users/123")
    assert response.status_code == 200
    assert response.get_json(force=True) == [f"{drive}users", "123"]


def test_precompressed_asset_is_served_as_its_inner_type_with_an_encoding(static_site_client):
    # lets a page use a compressed copy of an asset directly, as in <script src="/script.js.br">
    response = static_site_client.get("/script.js.br")
    assert response.status_code == 200
    assert response.headers["Content-Type"].split(";")[0] in ("text/javascript", "application/javascript")
    assert response.headers["Content-Encoding"] == "br"


def test_compressed_file_without_a_known_inner_type(static_site_client):
    response = static_site_client.get("/data.xz")
    assert response.headers["Content-Type"] == "application/octet-stream"
    assert response.headers["Content-Encoding"] == "xz"


def test_compressed_archive_is_treated_like_any_other_compressed_file(static_site_client):
    # a browser decompresses this in transit; see "Compressed downloads" in the static files docs
    response = static_site_client.get("/bundle.tar.gz")
    assert response.headers["Content-Type"] == "application/x-tar"
    assert response.headers["Content-Encoding"] == "gzip"


def test_file_is_sent_with_the_type_that_python_gives_it_whatever_the_machine_says(tmp_path, caplog, monkeypatch):
    # The functions of mimetypes add what the machine says, such as the windows registry, where a program can
    # have named .mjs text/plain. A browser does not run a module script that is sent as text/plain.
    monkeypatch.setattr(mimetypes, "guess_type", lambda *args, **kwargs: ("text/plain", None))
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": FILE_SERVER, "site/app.mjs": "export {}"})

    content_type = client.get("/app.mjs").headers["Content-Type"].split(";")[0]
    # Python's own table says text/javascript from 3.12, and application/javascript before: a browser runs either
    assert content_type in ("text/javascript", "application/javascript")


def test_handler_can_serve_a_compressed_archive_as_a_download(static_site_client):
    for method in (static_site_client.get, static_site_client.head):
        response = method("/downloads/bundle.tar.gz")
        assert response.status_code == 200
        assert response.headers["Content-Type"] == "application/gzip"
        assert "Content-Encoding" not in response.headers
        assert response.headers["ETag"]


# a file with more than one dot in its name, as most files that a build makes have
STATIC_FILE = "/sub/file.name.txt"
STATIC_FILE_BODY = b"public\n"


def test_static_file_has_validators_and_must_be_revalidated(static_site_client):
    response = static_site_client.get(STATIC_FILE)
    assert response.status_code == 200
    assert response.data == STATIC_FILE_BODY
    # only a file that is stored compressed is sent with an encoding
    assert "Content-Encoding" not in response.headers
    assert response.headers["ETag"]
    assert response.headers["Last-Modified"]
    assert response.headers["Accept-Ranges"] == "bytes"
    # without this a browser may reuse its copy without asking, and an edited file would look stale
    assert response.headers["Cache-Control"] == "no-cache"


def test_static_file_etag_is_a_strong_validator_in_quotes(static_site_client):
    # as an ETag is written: in double quotes, and without the W/ of a weak one
    assert re.fullmatch(r'"[0-9a-f]+-[0-9a-f]+"', static_site_client.get(STATIC_FILE).headers["ETag"])


def test_static_file_head_has_the_same_validators(static_site_client):
    get_response = static_site_client.get(STATIC_FILE)
    head_response = static_site_client.head(STATIC_FILE)
    assert head_response.data == b""
    for header in ("ETag", "Last-Modified", "Accept-Ranges", "Content-Length"):
        assert head_response.headers[header] == get_response.headers[header], header


def test_static_file_not_modified_by_etag(static_site_client):
    etag = static_site_client.get(STATIC_FILE).headers["ETag"]
    response = static_site_client.get(STATIC_FILE, headers={"If-None-Match": etag})
    assert response.status_code == 304
    assert response.data == b""


def test_static_file_not_modified_by_date(static_site_client):
    last_modified = static_site_client.get(STATIC_FILE).headers["Last-Modified"]
    response = static_site_client.get(STATIC_FILE, headers={"If-Modified-Since": last_modified})
    assert response.status_code == 304
    assert response.data == b""


def test_static_file_sent_again_when_etag_differs(static_site_client):
    response = static_site_client.get(STATIC_FILE, headers={"If-None-Match": '"something-else"'})
    assert response.status_code == 200
    assert response.data == STATIC_FILE_BODY


def test_static_file_range(static_site_client):
    response = static_site_client.get(STATIC_FILE, headers={"Range": "bytes=1-3"})
    assert response.status_code == 206
    assert response.data == STATIC_FILE_BODY[1:4]
    assert response.headers["Content-Range"] == f"bytes 1-3/{len(STATIC_FILE_BODY)}"
    assert response.headers["Content-Length"] == "3"


def test_static_file_range_from_an_offset_to_the_end(static_site_client):
    response = static_site_client.get(STATIC_FILE, headers={"Range": "bytes=4-"})
    assert response.status_code == 206
    assert response.data == STATIC_FILE_BODY[4:]


def test_static_file_range_past_the_end_is_refused(static_site_client):
    response = static_site_client.get(STATIC_FILE, headers={"Range": "bytes=100-200"})
    assert response.status_code == 416
    assert response.headers["Content-Range"] == f"bytes */{len(STATIC_FILE_BODY)}"


# 102,400 bytes: several of the chunks that a file is read in, and no two of them alike
VIDEO = bytes(range(256)) * 400


def _file_server_whose_file_is_watched(tmp_path, caplog, monkeypatch):
    """Return (client, watched) for a site that serves VIDEO at /video.bin.

    watched.opened and watched.closed are how many times the file was opened and closed, and watched.read is
    how many bytes were read from it.
    """
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "video.bin").write_bytes(VIDEO)
    (tmp_path / "site.tree.get.py").write_text(FILE_SERVER)
    video, real_open = str(tmp_path.resolve() / "site" / "video.bin"), open
    watched = SimpleNamespace(opened=0, closed=0, read=0)

    class WatchedFile(io.BufferedReader):
        def read(self, size=-1):
            data = super().read(size)
            watched.read += len(data)
            return data

        def close(self):
            watched.closed += not self.closed
            super().close()

    def open_and_watch(path, *args, **kwargs):
        if str(path) != video:
            return real_open(path, *args, **kwargs)
        watched.opened += 1
        return WatchedFile(io.FileIO(path))

    monkeypatch.setattr(builtins, "open", open_and_watch)
    return _tmp_site_client(tmp_path, caplog), watched


@pytest.mark.parametrize(("range_header", "start", "stop"), [
    ("bytes=100000-100002", 100000, 100003),
    # longer than a chunk, and neither end is where a chunk ends
    ("bytes=10000-50000", 10000, 50001),
    ("bytes=102395-", 102395, 102400),
    ("bytes=-5", 102395, 102400),
])
def test_range_request_reads_the_bytes_that_it_sends_and_no_others(
    tmp_path, caplog, monkeypatch, range_header, start, stop
):
    client, watched = _file_server_whose_file_is_watched(tmp_path, caplog, monkeypatch)

    response = client.get("/video.bin", headers={"Range": range_header})

    assert (response.status_code, response.data) == (206, VIDEO[start:stop])
    # the file is read from the first byte of the range, and not from its start up to there
    assert (watched.opened, watched.read) == (1, stop - start)


def test_whole_file_is_read_once_when_no_range_is_asked_for(tmp_path, caplog, monkeypatch):
    client, watched = _file_server_whose_file_is_watched(tmp_path, caplog, monkeypatch)

    assert client.get("/video.bin").data == VIDEO
    assert (watched.opened, watched.read) == (1, len(VIDEO))


def test_file_is_not_read_for_a_request_that_is_sent_none_of_it(tmp_path, caplog, monkeypatch):
    client, watched = _file_server_whose_file_is_watched(tmp_path, caplog, monkeypatch)
    etag = client.head("/video.bin").headers["ETag"]

    answers = [
        client.head("/video.bin"),
        client.get("/video.bin", headers={"If-None-Match": etag}),
        client.get("/video.bin", headers={"Range": "bytes=200000-"}),
    ]
    # as a server closes a response once it is sent
    for answer in answers:
        answer.close()

    assert [answer.status_code for answer in answers] == [200, 304, 416]
    # The file is opened for the two HEAD requests and the 304, so that they fail as a GET for it would, and
    # it is closed again, though nothing was read. The 416 is refused before it is opened.
    assert (watched.opened, watched.closed, watched.read) == (3, 3, 0)


def test_file_that_cannot_be_opened_is_answered_by_the_500_handler(tmp_path, caplog, monkeypatch):
    client = _site_of(
        tmp_path,
        caplog,
        {"site.tree.get.py": FILE_SERVER, "site.500.py": SORRY_500_HANDLER, "site/locked.txt": "secret"},
    )
    real_open = open

    def open_all_but_locked(path, *args, **kwargs):
        # as a file that another program has locked, or that the user the server runs as may not read
        if str(path).endswith("locked.txt"):
            raise PermissionError(13, "Permission denied", str(path))
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", open_all_but_locked)
    get, head = client.get("/locked.txt"), client.head("/locked.txt")

    # It was opened once its body was sent, after the server had the headers of a 200: the server answered
    # it, and Cylinder's log said 200. A HEAD request was a 200, and has the answer of its GET now.
    assert (get.status_code, get.data, head.status_code) == (500, b"sorry", 500)
    assert "PermissionError" in caplog.text


def _escape_site_app(caplog, app_map_func=None):
    def default_app_map(request):
        return "test_sites", "escape_site"

    app = cylinder.get_app(app_map_func or default_app_map, log_level=logging.DEBUG, log_handler=caplog.handler)
    return app


def test_late_hook_failing_after_abort_is_contained(caplog):
    response = _escape_site_app(caplog).test_client().get("/late_after_abort")
    assert response.status_code == 500
    assert "division by zero" in caplog.text


def test_late_hook_failing_after_redirect_is_contained(caplog):
    response = _escape_site_app(caplog).test_client().get("/late_after_redirect")
    assert response.status_code == 500
    assert "Location" not in response.headers


def test_error_handler_can_abort_with_another_status(caplog):
    response = _escape_site_app(caplog).test_client().get("/handler_aborts")
    assert response.status_code == 404
    # the abort is final: a second error handler does not run, so two handlers can never loop
    assert "Site-404-Handler" not in response.headers


def test_error_handler_can_redirect(caplog):
    response = _escape_site_app(caplog).test_client().get("/handler_redirects")
    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_broken_500_handler_is_contained(caplog):
    response = _escape_site_app(caplog).test_client().get("/broken_500")
    assert response.status_code == 500
    assert "the 500 handler is broken" in caplog.text
    # it is not asked to answer for its own failure, so whatever it does happens once
    assert caplog.text.count("the 500 handler is running") == 1


def test_500_handler_that_aborts_with_500_runs_once(caplog):
    response = _escape_site_app(caplog).test_client().get("/aborting_500")
    assert response.status_code == 500
    assert caplog.text.count("the 500 handler is running") == 1


@pytest.mark.parametrize("error_handlers", [{}, {"site.500.py": SORRY_500_HANDLER}])
def test_uncaught_exception_is_logged_once_whether_or_not_a_500_handler_answers(tmp_path, caplog, error_handlers):
    client = _site_of(tmp_path, caplog, {"site.page.get.py": PAGE_THAT_FAILS, **error_handlers})
    response = client.get("/")
    assert response.status_code == 500
    assert b"division by zero" not in response.data
    assert caplog.text.count("ZeroDivisionError: division by zero") == 1


def test_exception_in_another_error_handler_is_logged_where_a_500_handler_answers(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.404.py": PAGE_THAT_FAILS,
        "site.500.py": SORRY_500_HANDLER,
    })
    response = client.get("/missing")
    assert (response.status_code, response.text) == (500, "sorry")
    assert caplog.text.count("ZeroDivisionError: division by zero") == 1


def test_500_handler_is_passed_the_exception_that_was_raised_and_the_late_hook_runs_on_its_answer(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": PAGE_THAT_FAILS,
        "site.500.py": 'def main(e):\n    return f"{type(e).__name__} for {e.original_exception!r}"\n',
        "site.hook.late.py": _hook("root-late"),
    })

    response = client.get("/")

    assert (response.status_code, response.headers.getlist("Ran")) == (500, ["root-late"])
    assert response.text == "InternalServerError for ZeroDivisionError('division by zero')"


@pytest.mark.parametrize("failing_handler", ["site.500.py", "site.404.py"])
def test_late_hook_after_a_failing_error_handler_is_passed_the_exception_that_the_handler_raised(
    tmp_path, caplog, failing_handler
):
    # It was given Cylinder's own wrapper of it, an InternalServerError, where the 500 handler was the one that failed.
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": PAGE_THAT_FAILS,
        failing_handler: "def main():\n    {}['missing']\n",
        "site.hook.late.py": 'def main(response, e):\n    response.headers["Original"] = repr(e.original_exception)\n    return response\n',
    })

    response = client.get("/" if failing_handler == "site.500.py" else "/nothing-here")

    assert (response.status_code, response.headers["Original"]) == (500, "KeyError('missing')")


def test_late_hook_that_fails_is_answered_by_the_500_handler(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": HOME_PAGE,
        "site.hook.late.py": "def main():\n    1 / 0\n",
        "site.500.py": SORRY_500_HANDLER,
    })

    response = client.get("/")

    assert (response.status_code, response.text) == (500, "sorry")


def test_abort_sends_werkzeugs_page_for_the_status_with_the_description_it_is_given(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": "def main(abort):\n    abort(401)\n",
        "site.page.post.py": 'def main(abort):\n    abort(400, "The id parameter is required")\n',
    })

    response = client.get("/")
    assert (response.status_code, response.mimetype) == (401, "text/html")
    assert "<h1>Unauthorized</h1>" in response.text

    response = client.post("/")
    assert response.status_code == 400
    assert "<p>The id parameter is required</p>" in response.text


def test_argument_after_the_status_of_an_error_is_its_description_whatever_its_class_takes_first(
    tmp_path, caplog
):
    # Werkzeug's class for 405 takes the methods of an Allow header first, and its class for 416 the length
    # of a file: given the description there, they sent "Allow: O, n, l, y" and "Content-Range: bytes */B"
    client = _site_of(tmp_path, caplog, {
        "site/a405.page.get.py": 'def main(abort):\n    abort(405, "Only POST here")\n',
        "site/a416.page.get.py": 'def main(abort):\n    abort(416, "Bad range")\n',
        # what else a class takes is passed by name
        "site/allow.page.get.py": 'def main(abort):\n    abort(405, "Only POST here", valid_methods=["POST"])\n',
    })

    for path, status, description in (("/a405", 405, "Only POST here"), ("/a416", 416, "Bad range")):
        response = client.get(path)
        assert response.status_code == status
        assert f"<p>{description}</p>" in response.text
        assert "Allow" not in response.headers
        assert "Content-Range" not in response.headers

    response = client.get("/allow")
    assert (response.headers["Allow"], "<p>Only POST here</p>" in response.text) == ("POST", True)


def test_error_handler_is_given_the_response_for_the_error_and_can_change_its_status(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": "def main(abort):\n    abort(502)\n",
        "site.502.py": (
            "def main(response):\n"
            '    given = f"{response.status_code} {\'Bad Gateway\' in response.get_data(as_text=True)}"\n'
            "    response.status_code = 200\n"
            '    return "was given " + given\n'
        ),
    })

    response = client.get("/")

    assert (response.status_code, response.text) == (200, "was given 502 True")


def test_error_handler_nearest_the_url_answers(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.404.py": 'def main():\n    return "the site says no"\n',
        "site/API.404.py": 'def main():\n    return "the API says no"\n',
        "site/API/users.page.get.py": HOME_PAGE,
    })

    assert client.get("/missing").text == "the site says no"
    assert client.get("/API/missing").text == "the API says no"
    assert client.get("/API/users/1").text == "the API says no"


class InsufficientStorage(werkzeug.exceptions.HTTPException):
    """The status that Errors adds with abort_extra, and that werkzeug has no class for."""

    code = 507
    name = "Insufficient Storage"
    description = "The server has insufficient storage to complete the request"


def test_status_added_with_abort_extra_is_aborted_with_and_handled_like_any_other(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text("def main(abort):\n    abort(507)\n")
    # without abort_extra, abort() knows of no such status, and that is an error of its own
    assert _tmp_site_client(tmp_path, caplog).get("/").status_code == 500
    client = _tmp_site_client(tmp_path, caplog, abort_extra={507: InsufficientStorage})

    response = client.get("/")
    assert response.status_code == 507
    # without a file for the status, the page is made from the name and the description of the class
    assert "<h1>Insufficient Storage</h1>" in response.text
    assert "<p>The server has insufficient storage to complete the request</p>" in response.text

    (tmp_path / "site.507.py").write_text('def main(e):\n    return "out of room: " + e.name\n')
    response = client.get("/")
    assert (response.status_code, response.text) == (507, "out of room: Insufficient Storage")
    # the file answers for the class, and does not take its place: without abort_extra it is an error still
    assert _tmp_site_client(tmp_path, caplog).get("/").status_code == 500


def test_class_added_with_abort_extra_can_be_raised_where_no_abort_is_at_hand(tmp_path, caplog):
    _site_of(tmp_path, caplog, {
        "site.page.get.py": 'def main(abort):\n    abort(507, "Disk full")\n',
        # as in a module that a handler calls, which is passed no abort()
        "site/raised.page.get.py": 'def main(InsufficientStorage):\n    raise InsufficientStorage("Disk full")\n',
        "site.507.py": 'def main(e):\n    return f"{e.code} {e.name}: {e.description}"\n',
    })
    client = _tmp_site_client(
        tmp_path, caplog, {"InsufficientStorage": InsufficientStorage}, abort_extra={507: InsufficientStorage}
    )

    # the same error either way, answered by the same file
    assert client.get("/").text == client.get("/raised").text == "507 Insufficient Storage: Disk full"


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_abort_redirects_with_each_status_that_is_a_redirect(tmp_path, caplog, status):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": f'def main(abort):\n    abort({status}, "https://example.com/elsewhere")\n',
        # a redirect is not an error, so a file named for its status is not an error handler for it
        f"site.{status}.py": 'def main():\n    return "an error handler ran"\n',
        "site.hook.late.py": _hook("root-late"),
    })

    response = client.get("/")

    assert (response.status_code, response.data) == (status, b"")
    assert response.headers["Location"] == "https://example.com/elsewhere"
    # late hooks still run on a redirect, so they can add headers to it
    assert response.headers.getlist("Ran") == ["root-late"]


# A redirect that has nowhere to go is a mistake in the code. It went to "/", and a browser keeps a 301
# there as the new home of the page.
@pytest.mark.parametrize("call", ["abort(301)", "abort(302, None)", 'abort(307, "")', 'abort(308, b"/login")'])
def test_redirect_without_a_url_to_send_the_client_to_is_an_error(tmp_path, caplog, call):
    client = _site_of(tmp_path, caplog, {"site.page.get.py": f"def main(abort):\n    {call}\n"})

    response = client.get("/")

    assert (response.status_code, response.headers.get("Location")) == (500, None)
    assert f"abort({call[6:9]}) needs the URL to redirect to, as a str" in caplog.text


def test_late_hook_is_passed_the_exception_that_the_response_is_for(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": HOME_PAGE,
        "site.page.post.py": "def main(abort):\n    abort(400)\n",
        "site.page.put.py": "def main(abort):\n    abort(409)\n",
        # an error handler that aborts has the last word, and its exception is the one that is left
        "site.409.py": "def main(abort):\n    abort(410)\n",
        "site.hook.late.py": (
            'def main(response, e):\n    response.headers["Late-Hook-Saw"] = str(e and e.code)\n    return response\n'
        ),
    })

    saw = [client.open("/", method=method).headers["Late-Hook-Saw"] for method in ("GET", "POST", "PUT")]

    assert saw == ["None", "400", "410"]


def test_response_that_ends_a_request_is_sent_as_it_is_where_its_status_has_an_error_handler(tmp_path, caplog):
    # a page that builds its own error, as an API does with a JSON body, is not given the site's error page
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": (
            "def main(response, abort):\n"
            "    response.status_code = 404\n"
            '    response.data = "no such user"\n'
            "    abort(response)\n"
        ),
        "site.404.py": "def main():\n    return \"the site's 404 page\"\n",
        "site.hook.late.py": (
            'def main(response, e):\n    response.headers["Late-Hook-Saw"] = str(e.code)\n    return response\n'
        ),
    })

    response = client.get("/")

    assert (response.status_code, response.text) == (404, "no such user")
    # the late hooks still run on it, and the error handler is there for every other 404
    assert response.headers["Late-Hook-Saw"] == "None"
    assert client.get("/nowhere").text == "the site's 404 page"


def test_exception_in_app_map_is_contained_and_logged(caplog):
    def app_map_func(request):
        raise RuntimeError("database is down")

    response = _escape_site_app(caplog, app_map_func).test_client().get("/")
    assert response.status_code == 500
    assert b"database is down" not in response.data
    assert "database is down" in caplog.text
    assert "request completed" in caplog.text


def test_app_map_can_abort(caplog):
    def app_map_func(request, abort):
        abort(403)

    response = _escape_site_app(caplog, app_map_func).test_client().get("/")
    assert response.status_code == 403


def test_app_map_can_redirect(caplog):
    def app_map_func(request, abort):
        abort(302, "/maintenance")

    response = _escape_site_app(caplog, app_map_func).test_client().get("/")
    assert response.status_code == 302
    assert response.headers["Location"] == "/maintenance"


def test_log_level_is_debug_unless_another_is_asked_for(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)

    assert _tmp_site_client(tmp_path, caplog).get("/").text == "home"
    # how the request was routed, and then the one line that every request gets
    assert "passing request to" in caplog.text
    assert "request completed" in caplog.text

    caplog.clear()
    assert _tmp_site_client(tmp_path, caplog, log_level=logging.INFO).get("/").text == "home"
    assert "passing request to" not in caplog.text
    assert "request completed" in caplog.text


def test_time_that_a_request_took_is_not_read_from_the_system_clock(tmp_path, caplog, monkeypatch):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog)
    # the system clock, set back ten seconds every time it is read, as a correction to it can set it back
    system_clock = itertools.count(time.time(), -10)
    monkeypatch.setattr(time, "time", lambda: next(system_clock))

    assert client.get("/").text == "home"

    # the time that the handler file took, and the time that the request took
    took = [int(ms) for ms in re.findall(r"completed in (-?\d+) ms", caplog.text)]
    assert len(took) == 2
    assert min(took) >= 0


def test_edited_handler_takes_effect_on_the_next_request(tmp_path, caplog):
    handler = tmp_path / "site.page.get.py"
    client = _tmp_site_client(tmp_path, caplog)

    handler.write_text('def main():\n    return "first"\n')
    assert client.get("/").text == "first"

    handler.write_text('def main():\n    return "second, and longer"\n')
    assert client.get("/").text == "second, and longer"


def test_edit_that_keeps_the_length_takes_effect_within_the_same_second(tmp_path, caplog, monkeypatch):
    # Python's bytecode cache cannot tell these two saves apart: it compares whole seconds and the length.
    # Writing bytecode is the default, and is turned on here in case the environment turned it off.
    monkeypatch.setattr(sys, "dont_write_bytecode", False)
    handler = tmp_path / "site.page.get.py"
    client = _tmp_site_client(tmp_path, caplog)
    saved_at = 1_800_000_000 * 10**9  # in nanoseconds; the two saves below are a millisecond apart

    handler.write_text('def main():\n    return "1"\n')
    os.utime(handler, ns=(saved_at, saved_at))
    assert client.get("/").text == "1"

    handler.write_text('def main():\n    return "2"\n')
    os.utime(handler, ns=(saved_at + 10**6, saved_at + 10**6))
    assert client.get("/").text == "2"


def test_edit_takes_effect_where_both_saves_get_the_same_modification_time(tmp_path, caplog):
    handler = tmp_path / "site.page.get.py"
    client = _tmp_site_client(tmp_path, caplog)
    # what a filesystem that keeps times in whole seconds stores for two saves made in this second
    this_second = time.time_ns() // 10**9 * 10**9

    handler.write_text('def main():\n    return "1"\n')
    os.utime(handler, ns=(this_second, this_second))
    assert client.get("/").text == "1"

    handler.write_text('def main():\n    return "2"\n')
    os.utime(handler, ns=(this_second, this_second))
    assert client.get("/").text == "2"


def test_handler_that_was_saved_more_than_two_seconds_ago_is_compiled_once(tmp_path, caplog, monkeypatch):
    handler = tmp_path / "site.page.get.py"
    handler.write_text(HOME_PAGE)
    # Operations says two seconds: for that long after a save, a file is compiled again for every request.
    saved_at = time.time_ns() - 25 * 10**8  # two and a half seconds ago
    os.utime(handler, ns=(saved_at, saved_at))
    compiled = []
    source_to_code = importlib.machinery.SourceFileLoader.source_to_code
    monkeypatch.setattr(
        importlib.machinery.SourceFileLoader,
        "source_to_code",
        lambda self, data, path: compiled.append(path) or source_to_code(self, data, path),
    )
    client = _tmp_site_client(tmp_path, caplog)

    assert [client.get("/").text for _ in range(3)] == ["home"] * 3
    assert len(compiled) == 1


def test_handler_file_runs_again_on_every_request(tmp_path, caplog):
    # module-level state must not carry over from one request to the next
    (tmp_path / "site.page.get.py").write_text(
        "calls = []\n\ndef main():\n    calls.append(1)\n    return str(len(calls))\n"
    )
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == "1"
    assert client.get("/").text == "1"


def test_handler_with_a_syntax_error_works_once_it_is_fixed(tmp_path, caplog):
    handler = tmp_path / "site.page.get.py"
    client = _tmp_site_client(tmp_path, caplog)

    handler.write_text("def main(:\n")
    assert client.get("/").status_code == 500
    assert "SyntaxError" in caplog.text

    handler.write_text('def main():\n    return "fixed"\n')
    assert client.get("/").text == "fixed"


def test_handler_file_knows_where_it_is(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text("def main():\n    return __file__\n")

    assert _tmp_site_client(tmp_path, caplog).get("/").text == str(tmp_path.resolve() / "site.page.get.py")


# With the import from __future__, every annotation is a string. dataclasses then looks in the module of
# the class, which it finds by name in sys.modules, to tell that "count" is not a field.
DATACLASS_PAGE = """\
from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


@dataclass
class Greeting:
    count: ClassVar[int] = 0
    name: str


def main():
    return "hello " + Greeting("world").name
"""
PAGE_THAT_LOOKS_ITSELF_UP = """\
import sys

found = vars(sys.modules[__name__]) is globals()


def main():
    return f"{found} {__name__}"
"""
# The code outside main() does not go on until a second request has reached the same line. If none
# does within five seconds, wait() raises an error, and the answer is a 500.
PAGE_THAT_WAITS_FOR_ANOTHER_REQUEST = """\
import sys

import the_other_request

the_other_request.barrier.wait(5)
found = vars(sys.modules[__name__]) is globals()


def main():
    return f"{found} {__name__}"
"""
# Cylinder cannot call this main(), so the file calls it once itself: every line of a handler file that a
# test writes has to run, or the suite is short of full coverage.
PAGE_THAT_WAITS_AND_ASKS_FOR_TOO_MUCH = """\
import the_other_request

the_other_request.barrier.wait(5)


def main(no_such_parameter):
    return no_such_parameter


main(None)
"""


def _app_whose_page_waits(tmp_path, caplog, monkeypatch, source):
    """Return an app whose page for "/" is source, which waits for a second request to reach the same line."""
    (tmp_path / "site.page.get.py").write_text(source)
    monkeypatch.setitem(sys.modules, "the_other_request", SimpleNamespace(barrier=threading.Barrier(2)))
    return cylinder.get_app(lambda request: (tmp_path, "site"), log_handler=caplog.handler)


def _answers_to_two_requests_at_once(app):
    with concurrent.futures.ThreadPoolExecutor(2) as threads:
        return sorted(threads.map(lambda _: app.test_client().get("/").text, range(2)))


def test_dataclass_in_a_handler_file_can_have_annotations_that_are_strings(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(DATACLASS_PAGE)

    assert _tmp_site_client(tmp_path, caplog).get("/").text == "hello world"


def test_handler_file_is_the_module_of_its_name_while_its_code_runs(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(PAGE_THAT_LOOKS_ITSELF_UP)
    client = _tmp_site_client(tmp_path, caplog)

    # the name is the path of the file, and the same for one request after another
    assert [client.get("/").text for _ in range(2)] == [f"True {tmp_path.resolve() / 'site.page.get.py'}"] * 2


def test_two_requests_run_the_code_outside_main_of_one_handler_file_at_once(tmp_path, caplog, monkeypatch):
    app = _app_whose_page_waits(tmp_path, caplog, monkeypatch, PAGE_THAT_WAITS_FOR_ANOTHER_REQUEST)

    answers = _answers_to_two_requests_at_once(app)
    # neither waited for the other, and each found its own module, under a name of its own
    assert [answer.split()[0] for answer in answers] == ["True", "True"]
    assert answers[0] != answers[1]
    # The next two get the same two names. A new name for each request would leave something behind for
    # each one, wherever a file keeps something by its name, as logging.getLogger(__name__) does.
    assert _answers_to_two_requests_at_once(app) == answers


def test_log_gives_the_path_of_a_handler_file_and_not_the_name_of_its_module(tmp_path, caplog, monkeypatch):
    app = _app_whose_page_waits(tmp_path, caplog, monkeypatch, PAGE_THAT_WAITS_FOR_ANOTHER_REQUEST)
    path = str(tmp_path.resolve() / "site.page.get.py")

    # one of the two ran the file as a module that has a number after its name
    assert _answers_to_two_requests_at_once(app) == [f"True {path}", f"True {path}#2"]
    # the log says which file each was passed to, and how long the file took, by the path alone
    assert caplog.messages.count(f"passing request to {path}") == 2
    assert len([message for message in caplog.messages if message.startswith(f"{path} completed in ")]) == 2


def test_unknown_parameter_error_gives_the_path_of_a_handler_file_and_not_the_name_of_its_module(
    tmp_path, caplog, monkeypatch
):
    app = _app_whose_page_waits(tmp_path, caplog, monkeypatch, PAGE_THAT_WAITS_AND_ASKS_FOR_TOO_MUCH)
    path = str(tmp_path.resolve() / "site.page.get.py")

    _answers_to_two_requests_at_once(app)

    assert caplog.text.count(f"{path} asks for the parameter 'no_such_parameter'") == 2


@pytest.mark.parametrize(("source", "status"), [('def main():\n    return "home"\n', 200), ("1 / 0\n", 500)])
def test_handler_file_is_not_left_in_sys_modules(tmp_path, caplog, source, status):
    # a module that stayed there would be state kept from one request to the next
    (tmp_path / "site.page.get.py").write_text(source)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").status_code == status
    assert not [name for name in sys.modules if name.startswith(str(tmp_path.resolve()))]
    # and a file that failed does not keep the next one from running
    assert client.get("/").status_code == status


def test_error_after_a_static_file_drops_the_headers_that_describe_the_file(tmp_path, caplog):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "style.css").write_text("body { color: red }\n")
    (tmp_path / "site.tree.get.py").write_text(FILE_SERVER)
    client = _tmp_site_client(tmp_path, caplog)
    assert "ETag" in client.get("/style.css").headers
    (tmp_path / "site.hook.late.py").write_text("def main(abort):\n    abort(403)\n")

    response = client.get("/style.css")

    assert response.status_code == 403
    for header in ("ETag", "Accept-Ranges", "Last-Modified"):
        assert header not in response.headers, header


def test_etag_set_before_a_redirect_is_dropped(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(
        'def main(response, abort):\n    response.headers["ETag"] = \'"of-the-page"\'\n    abort(302, "/login")\n'
    )

    response = _tmp_site_client(tmp_path, caplog).get("/")

    assert response.status_code == 302
    assert "ETag" not in response.headers


def test_download_handler_leaves_the_error_for_a_missing_download_alone(static_site_client):
    response = static_site_client.get("/downloads/missing.tar.gz")

    assert response.status_code == 404
    assert response.headers["Content-Type"].startswith("text/html")


ASSETS_HOOK = """
def main(response):
    # a late hook also runs on errors and redirects, which must not be kept for a year
    if response.status_code in (200, 206, 304):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response
"""


def test_late_hook_can_cache_the_files_of_a_directory_and_nothing_else(tmp_path, caplog):
    (tmp_path / "site" / "assets").mkdir(parents=True)
    (tmp_path / "site" / "assets" / "app.css").write_text("body {}\n")
    (tmp_path / "site" / "assets.tree.get.py").write_text(FILE_SERVER)
    (tmp_path / "site" / "assets.hook.late.py").write_text(ASSETS_HOOK)
    (tmp_path / "site" / "assets.hook.early.py").write_text(
        'def main(request, response, abort):\n    if "login" in request.args:\n        abort(302, "/login")\n'
        "    return response\n"
    )
    client = _tmp_site_client(tmp_path, caplog)
    forever = "public, max-age=31536000, immutable"

    whole = client.get("/assets/app.css")
    unchanged = client.get("/assets/app.css", headers={"If-None-Match": whole.headers["ETag"]})
    part = client.get("/assets/app.css", headers={"Range": "bytes=0-3"})
    assert [whole.status_code, unchanged.status_code, part.status_code] == [200, 304, 206]
    assert [r.headers["Cache-Control"] for r in (whole, unchanged, part)] == [forever] * 3

    missing = client.get("/assets/missing.css")
    past_the_end = client.get("/assets/app.css", headers={"Range": "bytes=999-"})
    redirect = client.get("/assets/app.css?login=1")
    assert [missing.status_code, past_the_end.status_code, redirect.status_code] == [404, 416, 302]
    assert all("immutable" not in r.headers.get("Cache-Control", "") for r in (missing, past_the_end, redirect))


def test_page_handler_serves_only_its_own_path(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == "home"
    for path in ("/missing", "/missing/deeper"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert "home" not in response.text, path


def test_page_handler_that_asks_for_remainder_still_serves_only_its_own_path(tmp_path, caplog):
    # which paths a handler serves is decided by its filename, and never by the parameters it asks for
    (tmp_path / "site.page.get.py").write_text(PAGE_THAT_SHOWS_REMAINDER)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == "saw "
    assert client.get("/a/b").status_code == 404


def test_tree_handler_serves_its_own_path_and_every_path_below(tmp_path, caplog):
    (tmp_path / "site.tree.get.py").write_text(PAGE_THAT_SHOWS_REMAINDER)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == "saw "
    assert client.get("/a/b").text == "saw a/b"
    assert client.head("/a/b").status_code == 200
    assert _status_and_allow(client.post("/a/b")) == (405, "GET, HEAD")


def test_tree_handler_does_not_have_to_ask_for_remainder(tmp_path, caplog):
    (tmp_path / "site.tree.get.py").write_text(HOME_PAGE)

    assert _tmp_site_client(tmp_path, caplog).get("/a/b").text == "home"


def test_at_one_path_the_method_counts_before_the_kind_of_page_handler(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        f"site.{suffix}.py": f'def main():\n    return "{suffix}"\n'
        for suffix in ("page.get", "tree.get", "tree.put", "page.default", "tree.default")
    })

    def answers(path):
        return [client.open(path, method=method).text for method in ("GET", "PUT", "POST")]

    # an exact method wins over .default, and of two files for the same method the .page. one wins
    assert answers("/") == ["page.get", "tree.put", "page.default"]
    # below the path of the files, the .tree. ones are the only ones left
    assert answers("/a") == ["tree.get", "tree.put", "tree.default"]


def test_page_handler_above_the_url_is_not_loaded(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.tree.get.py": PAGE_THAT_SHOWS_REMAINDER,
        "site/a.page.get.py": "1 / 0\n",
    })

    # a.page.get.py cannot serve a path below its own, so its file is not even run to find that out
    assert client.get("/a/b").text == "saw a/b"
    assert client.get("/a").status_code == 500


def test_path_below_a_handler_is_not_found_for_head_as_it_is_for_get(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.head("/").status_code == 200
    assert client.head("/missing").status_code == 404


def test_path_below_a_handler_is_not_found_for_any_method(tmp_path, caplog):
    (tmp_path / "site.page.post.py").write_text('def main():\n    return "posted"\n')
    (tmp_path / "site.page.default.py").write_text('def main():\n    return "anything"\n')
    client = _tmp_site_client(tmp_path, caplog)

    assert client.post("/").text == "posted"
    assert client.post("/missing").status_code == 404
    assert client.put("/").text == "anything"
    assert client.put("/missing").status_code == 404
    assert client.get("/").text == "anything"
    assert client.get("/missing").status_code == 404


def test_path_below_a_handler_goes_to_the_nearest_tree_handler_above(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": HOME_PAGE,
        "site/a/b.tree.get.py": PAGE_THAT_SHOWS_REMAINDER,
        "site/a/b/c.page.get.py": 'def main():\n    return "c"\n',
    })

    assert client.get("/").text == "home"
    assert client.get("/a/b/c").text == "c"
    # c.page.get.py serves its own path only, so the path below it goes up to b.tree.get.py
    assert client.get("/a/b/c/d").text == "saw c/d"
    assert client.get("/a/b/other").text == "saw other"
    # above /a/b only the root handler is left, and it is not a .tree. file either
    assert client.get("/a/other").status_code == 404


def test_early_hook_runs_before_a_url_that_no_page_serves_is_turned_down(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    (tmp_path / "site.hook.early.py").write_text(
        "def main(request, response, abort):\n"
        '    response.headers["X-Early"] = "ran"\n'
        '    if "anonymous" in request.args:\n'
        '        abort(302, "/login")\n'
        "    return response\n"
    )
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == "home"
    response = client.get("/missing")
    assert response.status_code == 404
    assert response.headers["X-Early"] == "ran"
    # a hook that turns a visitor away answers first, so it does not reveal which URLs exist
    assert client.get("/missing?anonymous=1").status_code == 302


def test_url_that_no_page_serves_is_answered_by_the_error_handler_and_the_late_hook(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    (tmp_path / "site.page.post.py").write_text(HOME_PAGE)
    (tmp_path / "site.404.py").write_text('def main(remainder):\n    return "nothing at " + "/".join(remainder)\n')
    (tmp_path / "site.405.py").write_text('def main(request):\n    return "no way to " + request.method\n')
    (tmp_path / "site.hook.late.py").write_text(
        'def main(response):\n    response.headers["X-Late"] = "ran"\n    return response\n'
    )
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/").text == client.post("/").text == "home"
    response = client.get("/a/b")
    assert (response.status_code, response.text) == (404, "nothing at a/b")
    assert response.headers["X-Late"] == "ran"

    # nothing is at /a/b for any method, and the page at / has no file for PUT
    response = client.post("/a/b")
    assert (response.status_code, response.text) == (404, "nothing at a/b")
    response = client.put("/")
    assert (response.status_code, response.text) == (405, "no way to PUT")
    assert response.headers["X-Late"] == "ran"


def test_method_that_a_url_has_no_page_for_gets_405_and_the_methods_that_have_one(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users.page.get.py": HOME_PAGE, "site/users.page.post.py": HOME_PAGE})

    # a file for GET answers HEAD as well
    assert _status_and_allow(client.delete("/users")) == (405, "GET, HEAD, POST")


def test_get_gets_405_where_only_other_methods_have_a_page(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/orders.page.post.py": HOME_PAGE})

    assert _status_and_allow(client.get("/orders")) == (405, "POST")
    assert _status_and_allow(client.head("/orders")) == (405, "POST")


def test_url_that_has_no_page_for_any_method_gets_404_whatever_the_method(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users.page.get.py": HOME_PAGE, "site/empty/README.txt": ""})

    # nothing is named missing, users.page.get.py serves its own path only, and empty is a directory
    for url in ("/missing", "/users/123", "/empty"):
        for method in ("GET", "HEAD", "POST", "DELETE", "PURGE"):
            assert _status_and_allow(client.open(url, method=method)) == (404, None), (url, method)


def test_file_is_not_served_where_no_handler_serves_files(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": HOME_PAGE,
        "site/logo.txt": "logo",
        "site/db.sqlite": "rows",
        "site/assets/site.css": "body {}",
    })

    assert client.get("/").text == "home"
    for url in ("/logo.txt", "/db.sqlite", "/assets/site.css"):
        for method in ("GET", "HEAD", "POST"):
            assert _status_and_allow(client.open(url, method=method)) == (404, None), (url, method)


def test_tree_handler_that_is_the_file_server_serves_the_files_beneath_it(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/assets.tree.get.py": FILE_SERVER,
        "site/assets/site.css": "body {}",
        "site/assets/img/logo.txt": "logo",
        "site/notes.txt": "not beneath the handler",
    })

    response = client.get("/assets/site.css")
    assert (response.status_code, response.text, response.mimetype) == (200, "body {}", "text/css")
    assert client.get("/assets/img/logo.txt").text == "logo"
    assert client.head("/assets/img/logo.txt").headers["Content-Length"] == "4"
    # a directory is not a file, and neither is a name that nothing has
    for url in ("/assets", "/assets/img", "/assets/missing.css", "/notes.txt"):
        assert client.get(url).status_code == 404, url


def test_page_handler_that_is_the_file_server_serves_the_one_file_it_is_named_for(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/robots.txt.page.get.py": FILE_SERVER,
        "site/robots.txt": "User-agent: *",
        "site/notes.txt": "no handler is named for this one",
    })

    assert client.get("/robots.txt").text == "User-agent: *"
    assert client.get("/notes.txt").status_code == 404


def test_file_server_beside_the_site_serves_every_file_in_it(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.tree.get.py": FILE_SERVER,
        "site/logo.txt": "logo",
        "site/css/site.css": "body {}",
    })

    assert client.get("/logo.txt").text == "logo"
    assert client.get("/css/site.css").text == "body {}"
    assert client.get("/").status_code == 404


def test_file_server_never_sends_a_handler_file_or_a_hidden_file(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.tree.get.py": FILE_SERVER,
        "site/plain.txt": "plain",
        "site/.env": "KEY=1",
        "site/.git/config": "[core]",
        "site/page.page.post.py": HOME_PAGE,
    })

    assert client.get("/plain.txt").text == "plain"
    for url in ("/.env", "/.git/config", "/page.page.post.py", "/site.tree.get.py"):
        assert client.get(url).status_code == 404, url


def test_page_handler_named_for_a_file_answers_in_place_of_the_file_server_above(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.tree.get.py": FILE_SERVER,
        "site/report.txt": "the file",
        "site/report.txt.page.get.py": 'def main():\n    return "the page"\n',
    })

    assert client.get("/report.txt").text == "the page"


IMMUTABLE_ASSETS = (
    "from cylinder import static_file\n\n"
    "def main(request, response, abort):\n"
    "    response = static_file(request, response, abort)\n"
    '    response.headers["Cache-Control"] = "public, max-age=31536000, immutable"\n'
    "    return response\n"
)


def test_handler_can_call_the_file_server_and_change_what_it_made(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/assets.tree.get.py": IMMUTABLE_ASSETS, "site/assets/app.js": "app"})

    response = client.get("/assets/app.js")
    assert (response.text, response.cache_control.immutable) == ("app", True)
    unchanged = client.get("/assets/app.js", headers={"If-None-Match": response.headers["ETag"]})
    assert (unchanged.status_code, unchanged.cache_control.immutable) == (304, True)
    # the file server aborts where it has no file to send, so the handler gets no further
    missing = client.get("/assets/missing.js")
    assert (missing.status_code, missing.cache_control.immutable) == (404, False)
    past_the_end = client.get("/assets/app.js", headers={"Range": "bytes=100-"})
    assert (past_the_end.status_code, past_the_end.cache_control.immutable) == (416, False)


def test_file_that_a_handler_serves_allows_the_methods_of_that_handler(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/assets.tree.get.py": FILE_SERVER, "site/assets/logo.txt": "logo"})

    assert _status_and_allow(client.post("/assets/logo.txt")) == (405, "GET, HEAD")


def test_allow_lists_what_the_tree_handlers_above_a_url_answer_too(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/api.tree.options.py": HOME_PAGE,
        "site/api/files.tree.get.py": PAGE_THAT_SHOWS_REMAINDER,
        "site/api/files.page.post.py": HOME_PAGE,
        "site/api/files/{name}.page.put.py": HOME_PAGE,
    })

    assert _status_and_allow(client.delete("/api/files")) == (405, "GET, HEAD, OPTIONS, POST")
    # files.page.post.py serves its own path only, and so does the page of the placeholder
    assert _status_and_allow(client.delete("/api/files/report")) == (405, "GET, HEAD, OPTIONS, PUT")
    assert _status_and_allow(client.delete("/api/files/report/pages")) == (405, "GET, HEAD, OPTIONS")


def test_allow_lists_only_the_files_that_a_request_can_reach(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/cache.page.purge.py": HOME_PAGE,
        # a method is put into filenames in lowercase letters, and hooks and error handlers are not pages
        "site/report.page.Get.py": HOME_PAGE,
        "site/report.page.f12.py": HOME_PAGE,
        "site/report.hook.early.py": _hook("early"),
        "site/report.404.py": 'def main():\n    return "nothing here"\n',
    })

    # a file can be named for a method that the site makes up
    assert _status_and_allow(client.get("/cache")) == (405, "PURGE")
    assert client.open("/cache", method="PURGE").text == "home"
    response = client.post("/report")
    assert (_status_and_allow(response), response.text) == ((404, None), "nothing here")
    # report.page.Get.py does not answer GET either, also where the filesystem would open it as report.page.get.py
    assert client.get("/report").status_code == 404


def test_early_hook_answers_before_a_405_says_which_methods_a_url_has(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/admin.hook.early.py": 'def main(request, abort):\n    abort(401)\n',
        "site/admin/reports.page.get.py": HOME_PAGE,
    })

    assert _status_and_allow(client.delete("/admin/reports")) == (401, None)


def test_405_is_answered_by_its_error_handler_and_keeps_the_allow_header(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": HOME_PAGE,
        "site.405.py": 'def main(request, e):\n    return f"no {request.method}, only {e.valid_methods}"\n',
    })

    response = client.put("/")

    assert _status_and_allow(response) == (405, "GET, HEAD")
    assert response.text == "no PUT, only ['GET', 'HEAD']"


def _hook_chain_site(tmp_path, caplog, files):
    """Return a client for a site with a page at /admin/reports, and the given hook files."""
    (tmp_path / "site" / "admin").mkdir(parents=True)
    (tmp_path / "site" / "admin" / "reports.page.default.py").write_text(_hook("page", 'return "reports"'))
    for name, source in files.items():
        (tmp_path / name).write_text(source)
    return _tmp_site_client(tmp_path, caplog)


def test_early_hooks_run_from_the_root_down_and_late_hooks_back_up(tmp_path, caplog):
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site/admin.hook.early.py": _hook("admin-early"),
        "site/admin/reports.hook.early.py": _hook("reports-early"),
        "site/admin/reports.hook.late.py": _hook("reports-late"),
        "site/admin.hook.late.py": _hook("admin-late"),
        "site.hook.late.py": _hook("root-late"),
    })

    response = client.get("/admin/reports")

    assert response.text == "reports"
    assert response.headers.getlist("Ran") == [
        "root-early", "admin-early", "reports-early", "page", "reports-late", "admin-late", "root-late"
    ]


def test_hook_runs_for_its_own_path_and_the_paths_below_and_for_none_beside(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/admin.hook.early.py": _hook("admin-early"),
        "site/admin.page.get.py": HOME_PAGE,
        "site/admin/reports.page.get.py": HOME_PAGE,
        "site/administrator.page.get.py": HOME_PAGE,
        "site/public/admin.page.get.py": HOME_PAGE,
    })

    def ran(url):
        response = client.get(url)
        return response.text, response.headers.getlist("Ran")

    assert ran("/admin") == ran("/admin/reports") == ("home", ["admin-early"])
    # a name that only starts the same way is another name, and so is the same name somewhere else
    assert ran("/administrator") == ran("/public/admin") == ("home", [])


def test_early_hook_above_still_applies_when_a_section_adds_its_own(tmp_path, caplog):
    # the root hook is the site's authentication; the hook added for /admin must not switch it off
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early", 'abort(401) if "anonymous" in request.args else None\n    return response'),
        "site/admin.hook.early.py": _hook("admin-early"),
    })

    assert client.get("/admin/reports").status_code == 200
    response = client.get("/admin/reports?anonymous=1")
    assert response.status_code == 401
    # the hook that turned the request away is the last thing that ran before the error
    assert response.headers.getlist("Ran") == ["root-early"]


def test_late_hooks_all_run_after_an_early_hook_aborts(tmp_path, caplog):
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early", 'abort(403) if "blocked" in request.args else None\n    return response'),
        "site/admin.hook.late.py": _hook("admin-late"),
        "site.hook.late.py": _hook("root-late"),
    })

    assert client.post("/admin/reports").headers.getlist("Ran") == ["root-early", "page", "admin-late", "root-late"]
    response = client.get("/admin/reports?blocked=1")

    assert response.status_code == 403
    assert response.headers.getlist("Ran") == ["root-early", "admin-late", "root-late"]


def _file_that_tells(name, body="return response"):
    """Return the source of a handler file that tells the test when its code outside main() runs, and when main() does."""
    return (
        "import the_test\n\n"
        f'the_test.ran.append("top of {name}")\n\n\n'
        "def main(request, response, abort):\n"
        f'    the_test.ran.append("{name}")\n'
        f"    {body}\n"
    )


def test_handler_file_is_run_when_its_turn_comes_and_not_for_a_request_that_was_turned_away_before_it(
    tmp_path, caplog, monkeypatch
):
    ran = []
    monkeypatch.setitem(sys.modules, "the_test", SimpleNamespace(ran=ran))
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": _file_that_tells("early hook", 'abort(401) if "anonymous" in request.args else None\n    return response'),
        "site.page.get.py": _file_that_tells("page"),
        "site.hook.late.py": _file_that_tells("late hook"),
    })

    client.get("/")
    # no file is run ahead of the ones before it, not even the code outside its main()
    assert ran == ["top of early hook", "early hook", "top of page", "page", "top of late hook", "late hook"]

    ran.clear()
    assert client.get("/?anonymous=1").status_code == 401
    # so nothing of the page runs for a request that the hook turned away
    assert ran == ["top of early hook", "early hook", "top of late hook", "late hook"]


def test_page_file_that_cannot_be_run_does_not_answer_a_request_that_an_early_hook_turns_away(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": "def main(abort):\n    abort(401)\n",
        "site.page.get.py": "def main(:\n",
    })

    # a visitor who is not let in is not told that the page is broken
    assert client.get("/").status_code == 401
    assert "SyntaxError" not in caplog.text


FILE_THAT_FAILS_OUTSIDE_MAIN = "1 / 0\n"
FILE_THAT_FAILS_IN_MAIN = "def main():\n    1 / 0\n"


@pytest.mark.parametrize("source", [FILE_THAT_FAILS_OUTSIDE_MAIN, FILE_THAT_FAILS_IN_MAIN], ids=["outside", "in"])
@pytest.mark.parametrize(("failing_file", "url", "ran"), [
    ("site/admin.hook.early.py", "/admin", ["root-early", "admin-late", "root-late"]),
    ("site/admin.page.get.py", "/admin", ["root-early", "admin-early", "admin-late", "root-late"]),
    ("site/admin.hook.late.py", "/admin", ["root-early", "admin-early", "page", "root-late"]),
    ("site.404.py", "/missing", ["root-early", "root-late"]),
])
def test_file_that_fails_outside_main_is_answered_like_one_whose_main_fails(
    tmp_path, caplog, source, failing_file, url, ran
):
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site/admin.hook.early.py": _hook("admin-early"),
        "site/admin.page.get.py": _hook("page", 'return "admin"'),
        "site/admin.hook.late.py": _hook("admin-late"),
        "site.hook.late.py": _hook("root-late"),
        "site.500.py": SORRY_500_HANDLER,
        failing_file: source,
    })

    response = client.get(url)

    # the 500 handler answers, and the hooks run on both sides of the file as they do around a main() that fails
    assert (response.status_code, response.text) == (500, "sorry")
    assert response.headers.getlist("Ran") == ran
    assert caplog.text.count("ZeroDivisionError: division by zero") == 1


def test_500_handler_file_that_fails_outside_main_gives_a_plain_500_as_one_whose_main_fails_does(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": PAGE_THAT_FAILS,
        "site.500.py": 'raise RuntimeError("the 500 handler is broken")\n',
    })

    response = client.get("/")

    assert response.status_code == 500
    assert "<h1>Internal Server Error</h1>" in response.text
    assert "the 500 handler is broken" in caplog.text


WAYS_THAT_ERROR_HANDLING_FAILS = {
    "the 500 handler raises": {"site.page.get.py": PAGE_THAT_FAILS, "site.500.py": FILE_THAT_FAILS_IN_MAIN},
    "the 500 handler aborts with a 500": {
        "site.page.get.py": PAGE_THAT_FAILS,
        "site.500.py": "def main(abort):\n    abort(500)\n",
    },
    "the 500 handler cannot be run": {
        "site.page.get.py": PAGE_THAT_FAILS,
        "site.500.py": FILE_THAT_FAILS_OUTSIDE_MAIN,
    },
}


@pytest.mark.parametrize("files", WAYS_THAT_ERROR_HANDLING_FAILS.values(), ids=WAYS_THAT_ERROR_HANDLING_FAILS)
def test_request_whose_error_handling_fails_keeps_its_headers_its_late_hooks_and_its_cleanup(tmp_path, caplog, files):
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    hooks = {"site.hook.early.py": _hook("root-early"), "site.hook.late.py": _hook("root-late")}
    for name, source in (hooks | files).items():
        (tmp_path / name).write_text(source)
    client = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client()

    response = client.get("/")
    response.close()

    # werkzeug's page for a 500, and nothing that a handler made of it
    assert (response.status_code, "<h1>Internal Server Error</h1>" in response.text) == (500, True)
    # a header that was set before is still there, and the late hook has run on the answer
    assert response.headers.getlist("Ran") == ["root-early", "root-late"]
    # what was registered with call_on_close() has run, and has run once
    assert closed == ["closed"]


def test_what_a_500_handler_set_up_before_it_failed_is_kept_as_well(tmp_path, caplog):
    handler = """\
def main(response, closed):
    response.headers["Ran"] = "500 handler"
    response.call_on_close(lambda: closed.append("500 handler"))
    1 / 0
"""
    closed = []
    files = {"site.page.get.py": PAGE_THAT_FAILS, "site.500.py": handler}
    response = _site_of(tmp_path, caplog, files, extras={"closed": closed}).get("/")
    response.close()

    assert (response.status_code, "<h1>Internal Server Error</h1>" in response.text) == (500, True)
    assert response.headers["Ran"] == "500 handler"
    assert closed == ["500 handler"]


# URLs that a redirect cannot be sent to. Werkzeug reads a Location as a URL when it writes the headers of a
# response, which is after every hook has run, and refuses one whose host it cannot read. No header can hold a
# line break. Each of these starts with a slash, as a check on the "next" of a login form asks.
URLS_THAT_CANNOT_BE_SENT = {
    "a host that werkzeug cannot read": '"//["',
    "a line break": '"/a\\nb"',
    "a carriage return": '"/a\\rb"',
}


@pytest.mark.parametrize("url", URLS_THAT_CANNOT_BE_SENT.values(), ids=URLS_THAT_CANNOT_BE_SENT)
def test_redirect_to_a_url_that_cannot_be_sent_is_an_error_where_abort_is_called(tmp_path, caplog, url):
    # found when the response was made or sent, it was a bare 500 that the 500 handler did not answer; found by
    # abort(), it is a 500 like any other
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site.page.get.py": f"def main(abort):\n    abort(302, {url})\n",
        "site.500.py": SORRY_500_HANDLER,
        "site.hook.late.py": _hook("root-late"),
    })

    response = client.get("/")

    assert (response.status_code, response.text, response.headers.get("Location")) == (500, "sorry", None)
    assert response.headers.getlist("Ran") == ["root-early", "root-late"]
    assert "ValueError" in caplog.text


def test_response_that_cannot_be_sent_gets_a_bare_500_and_still_has_its_cleanup(tmp_path, caplog):
    page = 'def main(response):\n    response.headers["Location"] = "//[::bad"\n    return response\n'
    (tmp_path / "site.page.get.py").write_text(page)
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    # the exception does not reach the server, which is the test client here
    response = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client().get("/")
    response.close()

    assert (response.status_code, "<h1>Internal Server Error</h1>" in response.text) == (500, True)
    assert "Location" not in response.headers
    assert closed == ["closed"]
    # the log has why, and the line for the request has the status that was sent
    assert "ValueError" in caplog.text
    assert "| 500 INTERNAL SERVER ERROR | request completed" in caplog.text


LATE_HOOK_THAT_LEAVES_HEADERS_THAT_NO_ERROR_CAN_TAKE_OVER = """def main(response, closed):
    response.call_on_close(lambda: closed.append("late hook"))
    response.headers = {"Ran": "late"}
    1 / 0
"""


def test_bare_500_closes_the_response_that_an_error_had_put_in_place_of_the_first(tmp_path, caplog):
    # The 500 of last resort closed the first response of the request, and not the latest: the one for the 404,
    # which the late hook was given. What the hook had registered with call_on_close() never ran.
    closed = []
    client = _site_of(tmp_path, caplog, {
        "site.page.get.py": "def main(abort):\n    abort(404)\n",
        "site.hook.late.py": LATE_HOOK_THAT_LEAVES_HEADERS_THAT_NO_ERROR_CAN_TAKE_OVER,
    }, extras={"closed": closed})

    response = client.get("/")
    response.close()

    assert (response.status_code, closed) == (500, ["late hook"])


class _HandlerThatRefusesAHeader(wsgiref.handlers.SimpleHandler):
    """wsgiref, with a rule of its own: it refuses X-Refused when it is given the headers, before app() returns."""

    def start_response(self, status, headers, exc_info=None):
        # in any letter case: the app of get_asgi_app() gives a server the names in lowercase
        if any(name.lower() == "x-refused" for name, _ in headers):
            raise AssertionError("X-Refused is refused here")
        return super().start_response(status, headers, exc_info)


def test_header_that_the_server_refuses_gets_a_bare_500_and_still_has_its_cleanup(tmp_path, caplog):
    # A server can refuse what Cylinder lets through: wsgiref and waitress once refused a header that only a server
    # may send, which Cylinder now refuses itself. The server once sent a 500 of its own for it: the log said 200,
    # and nothing that was registered with call_on_close() ran.
    page = 'def main(response):\n    response.headers["X-Refused"] = "yes"\n    return "page"\n'
    (tmp_path / "site.page.get.py").write_text(page)
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    app = cylinder.get_app(app_map_func, log_handler=caplog.handler)
    sent, server_errors = io.BytesIO(), io.StringIO()
    environ = werkzeug.test.EnvironBuilder(path="/").get_environ()
    _HandlerThatRefusesAHeader(io.BytesIO(), sent, server_errors, environ).run(_wsgi_app_of(app))

    # the server takes the 500 in place of the response that it refused, and has nothing to report
    assert sent.getvalue().startswith(b"HTTP/1.0 500 INTERNAL SERVER ERROR\r\n")
    assert b"<h1>Internal Server Error</h1>" in sent.getvalue()
    assert b"x-refused" not in sent.getvalue().lower()
    assert server_errors.getvalue() == ""
    assert closed == ["closed"]
    assert "X-Refused is refused here" in caplog.text
    assert "| 500 INTERNAL SERVER ERROR | request completed" in caplog.text


def test_handler_that_stops_the_program_is_not_answered_and_still_has_its_cleanup(tmp_path, caplog):
    # sys.exit() reaches the server. No response is given to the server then, which it would close once it had sent
    # it, and what call_on_close() registered never ran. The log said 200 for a response that was never sent.
    (tmp_path / "site.page.get.py").write_text("import sys\n\ndef main():\n    sys.exit(3)\n")
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    client = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client()

    with pytest.raises(SystemExit):
        client.get("/")
    assert closed == ["closed"]
    assert "| no response | request completed" in caplog.text


# What a handler can set that HTTP does not allow, that only a server may send, or that a server cannot write, as it
# writes the status and the headers in latin-1. Each is written with escapes, so the handler file is ASCII.
SETTINGS_THAT_HTTP_DOES_NOT_ALLOW = {
    "a filename in a header": 'response.headers["Content-Disposition"] = "attachment; filename=\\u65e5\\u672c.pdf"',
    "a status": 'response.status = "200 \\u65e5\\u672c"',
    "a control character in a value": 'response.headers["X-Note"] = "a\\x01b"',
    "a control character in the status": 'response.status = "200 O\\x7fK"',
    "a space in a name": 'response.headers["X Note"] = "a"',
    "a name that is not ASCII": 'response.headers["X-\\xe9"] = "a"',
    "an interim status": "response.status_code = 103",
    "a status past 599": "response.status_code = 600",
    "a status code that is not three digits": 'response.status = "+200 OK"',
    "a Content-Length that is not a number": 'response.headers["Content-Length"] = "abc"',
    "two Content-Lengths": 'response.headers.extend([("Content-Length", "0"), ("Content-Length", "0")])',
    "a header that only a server may send": 'response.headers["Connection"] = "close"',
    "a transfer coding": 'response.headers["Transfer-Encoding"] = "gzip"',
}


@pytest.mark.parametrize("line", SETTINGS_THAT_HTTP_DOES_NOT_ALLOW.values(), ids=SETTINGS_THAT_HTTP_DOES_NOT_ALLOW)
def test_response_that_http_does_not_allow_gets_a_bare_500_and_still_has_its_cleanup(tmp_path, caplog, line):
    # A server finds what it cannot send only when it writes the headers, where nothing can answer. Given a
    # character that latin-1 does not have, the client got a broken response, the log said 200, and the test client
    # saw nothing wrong. Given one that HTTP does not allow, Waitress sent it, and Uvicorn sent nothing at all.
    # Uvicorn sent nothing either for a status that is not a final one from 200 to 599, a Content-Length that is not
    # one number, or a Transfer-Encoding. Waitress and wsgiref refused a Connection, which Uvicorn sent.
    (tmp_path / "site.page.get.py").write_text(f"def main(response):\n    {line}\n    return response\n")
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    response = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client().get("/")
    response.close()

    assert (response.status_code, "<h1>Internal Server Error</h1>" in response.text) == (500, True)
    assert {name.lower() for name in response.headers.keys()} == {"content-type", "content-length"}
    assert closed == ["closed"]
    assert "a response cannot be sent with this line in its head" in caplog.text
    assert "| 500 INTERNAL SERVER ERROR | request completed" in caplog.text


def test_request_that_nothing_can_answer_gets_a_bare_500_and_still_has_its_cleanup(tmp_path, caplog):
    # werkzeug sends a dictionary of headers as it sends its own kind, but nothing can be copied from it
    page = 'def main(response):\n    response.headers = {"Ran": "page"}\n    1 / 0\n'
    (tmp_path / "site.page.get.py").write_text(page)
    (tmp_path / "site.hook.late.py").write_text(_hook("root-late"))
    closed = []

    def app_map_func(response):
        response.call_on_close(lambda: closed.append("closed"))
        return tmp_path, "site"

    response = cylinder.get_app(app_map_func, log_handler=caplog.handler).test_client().get("/")
    response.close()

    assert (response.status_code, "<h1>Internal Server Error</h1>" in response.text) == (500, True)
    # nothing of the response is kept, and no late hook is given it
    assert "Ran" not in response.headers
    assert closed == ["closed"]
    # the log has what the page raised, and why it could not be answered
    assert "ZeroDivisionError" in caplog.text
    assert "ValueError" in caplog.text


@pytest.mark.parametrize("method", ["GET", "HEAD", "POST", "DELETE", "MOVE"])
def test_hooks_run_for_every_method(tmp_path, caplog, method):
    # a hook is not named for a method, so no method is left out of a check that a hook makes
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site/admin.hook.early.py": _hook("admin-early"),
        "site/admin.hook.late.py": _hook("admin-late"),
    })

    assert client.open("/admin/reports", method=method).headers.getlist("Ran") == [
        "root-early", "admin-early", "page", "admin-late"
    ]


@pytest.mark.parametrize("method", ["HOOK", "EARLY", "LATE"])
def test_method_named_like_a_word_in_a_hook_filename_does_not_make_a_page_of_a_hook(tmp_path, caplog, method):
    client = _site_of(tmp_path, caplog, {
        "site/book.hook.early.py": _hook("book-early"),
        "site/book.hook.late.py": _hook("book-late"),
        "site/book.page.get.py": HOME_PAGE,
    })

    response = client.open("/book", method=method)

    # the hooks ran as hooks, and nothing answered as the page for the method
    assert _status_and_allow(response) == (405, "GET, HEAD")
    assert response.headers.getlist("Ran") == ["book-early", "book-late"]


def test_page_for_a_method_named_early_is_not_a_hook_for_another_url(tmp_path, caplog):
    # Were a hook named book.page.early.py, with no word between, this file would be two things at once:
    # the page that answers EARLY at /book, and the early hook for /book.page.
    client = _site_of(tmp_path, caplog, {
        "site/book.page.early.py": _hook("page-for-early", 'return "the page for EARLY at /book"'),
        "site/book.page/inner.page.get.py": HOME_PAGE,
    })

    assert client.open("/book", method="EARLY").text == "the page for EARLY at /book"
    response = client.get("/book.page/inner")
    assert (response.text, response.headers.getlist("Ran")) == ("home", [])


JSON_ONLY_HOOK_FROM_THE_HOOKS_GUIDE = """\
def main(request, response, abort):
    if request.method not in ("GET", "HEAD") and not request.is_json:
        abort(415)
    return response
"""


def test_hook_from_the_hooks_guide_checks_the_method_itself(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/API.hook.early.py": JSON_ONLY_HOOK_FROM_THE_HOOKS_GUIDE,
        "site/API/users.page.default.py": HOME_PAGE,
    })

    assert [client.get("/API/users").status_code, client.head("/API/users").status_code] == [200, 200]
    assert client.post("/API/users", json={"name": "x"}).status_code == 200
    assert client.post("/API/users", data="name=x").status_code == 415
    assert client.delete("/API/users").status_code == 415


@pytest.mark.parametrize(("ending", "status"), [("1 / 0", 500), ("abort(401)", 401), ('abort(301, "/")', 301)])
def test_late_hooks_above_still_run_after_one_below_them_fails_aborts_or_redirects(tmp_path, caplog, ending, status):
    client = _hook_chain_site(tmp_path, caplog, {
        "site/admin.hook.late.py": _hook("admin-late", ending),
        "site.hook.late.py": _hook("root-late"),
    })

    response = client.get("/admin/reports")

    assert response.status_code == status
    # the root hook has the last word on what the hook below ended with, and that hook is not run again
    assert response.headers.getlist("Ran") == ["page", "admin-late", "root-late"]


def test_method_that_cannot_name_a_file_runs_the_hooks_and_no_page(tmp_path, caplog):
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site.hook.late.py": _hook("root-late"),
    })

    assert client.open("/admin/reports", method="MOVE").headers.getlist("Ran") == [
        "root-early", "page", "root-late"
    ]
    # "default" already names the page for every other method, and the other two are not letters only
    for method in ("DEFAULT", "M-SEARCH", "F12"):
        response = client.open("/admin/reports", method=method)

        # reports.page.default.py answers for every method that could have a file of its own, and no other
        assert response.status_code == 501, method
        assert response.headers.getlist("Ran") == ["root-early", "root-late"], method


def test_method_that_cannot_name_a_file_is_answered_by_the_error_handler(tmp_path, caplog):
    (tmp_path / "site.page.default.py").write_text(HOME_PAGE)
    (tmp_path / "site.501.py").write_text('def main(request):\n    return "no " + request.method\n')
    client = _tmp_site_client(tmp_path, caplog)

    assert client.open("/", method="M-SEARCH").text == "no M-SEARCH"


def test_url_below_a_static_file_is_not_the_file(tmp_path, caplog):
    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "notes.txt").write_text("notes")
    (tmp_path / "site" / "notes.txt.page.get.py").write_text(FILE_SERVER)
    (tmp_path / "site.tree.get.py").write_text(PAGE_THAT_SHOWS_REMAINDER)
    client = _tmp_site_client(tmp_path, caplog)

    assert client.get("/notes.txt").text == "notes"
    assert client.get("/notes.txt/extra").text == "saw notes.txt/extra"


def test_url_below_a_missing_directory_costs_no_more_for_being_longer(tmp_path, caplog, monkeypatch):
    (tmp_path / "site").mkdir()
    (tmp_path / "site.404.py").write_text('def main(remainder):\n    return str(len(remainder))\n')
    client = _tmp_site_client(tmp_path, caplog)
    probes = _record_calls(monkeypatch, (os, "stat"), (os, "scandir"))

    assert client.get("/missing/a").text == "2"
    probes_for_a_short_url = len(probes)
    probes.clear()

    # every segment is still in remainder, but no file is looked for below a directory that is not there
    assert client.get("/missing" + "/a" * 2000).text == "2001"
    assert len(probes) == probes_for_a_short_url > 0


def _record_calls(monkeypatch, *functions):
    """Return a list that the first argument of every call to the given (module, name) functions goes on."""
    calls = []
    for module, name in functions:
        function = getattr(module, name)
        monkeypatch.setattr(
            module,
            name,
            lambda path, *args, _function=function, **options: (
                calls.append(str(path)) or _function(path, *args, **options)
            ),
        )
    return calls


def test_each_directory_is_read_once_in_a_request(tmp_path, caplog, monkeypatch):
    client = _hook_chain_site(tmp_path, caplog, {
        "site.hook.early.py": _hook("root-early"),
        "site/admin.hook.early.py": _hook("admin-early"),
        "site/admin.hook.late.py": _hook("admin-late"),
        "site.hook.late.py": _hook("root-late"),
    })
    # the directories were made a moment ago, so nothing that is read from them is kept for the next request
    read = _record_calls(monkeypatch, (os, "scandir"))

    assert client.get("/admin/reports").text == "reports"
    assert sorted(read) == [str(tmp_path.resolve() / name) for name in ("", "site", "site/admin")]


def _site_with_names_in_mixed_case(tmp_path, caplog):
    """Return a client for a site whose names would match in any letter case if the filesystem were asked.

    The default filesystems of windows and macOS open a file by its name in any letter case. Where the
    filesystem tells letter case apart, it turns down the same names by itself.
    """
    (tmp_path / "site" / "Admin" / "2024").mkdir(parents=True)
    (tmp_path / "site.tree.get.py").write_text(FILE_SERVER)
    (tmp_path / "site" / "Admin.hook.early.py").write_text(_hook("admin-hook"))
    (tmp_path / "site" / "Admin" / "Report.page.get.py").write_text('def main():\n    return "report"\n')
    (tmp_path / "site" / "Admin" / "Logo.txt").write_text("logo")
    (tmp_path / "site" / "Admin" / "2024" / "Notes.txt").write_text("notes")
    return _tmp_site_client(tmp_path, caplog)


def test_names_are_matched_in_the_letter_case_they_have_on_disk(tmp_path, caplog):
    client = _site_with_names_in_mixed_case(tmp_path, caplog)
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)

    assert client.get("/").text == "home"
    response = client.get("/Admin/Report")
    assert (response.text, response.headers.getlist("Ran")) == ("report", ["admin-hook"])
    assert client.get("/Admin/Logo.txt").text == "logo"
    # a name without letters has one spelling only
    assert client.get("/Admin/2024/Notes.txt").text == "notes"


@pytest.mark.parametrize("url", [
    "/Admin/report",  # a page handler
    "/Admin/logo.txt",  # a static file
    "/admin/Report",  # a directory above a page handler
    "/ADMIN/Logo.txt",  # a directory above a static file
    "/Admin/2024/notes.txt",
])
def test_name_in_another_letter_case_is_not_found(tmp_path, caplog, url):
    client = _site_with_names_in_mixed_case(tmp_path, caplog)

    response = client.get(url)

    assert response.status_code == 404
    # the hook is passed over along with the page: nothing ran that the URL did not spell exactly
    assert response.headers.getlist("Ran") == (["admin-hook"] if url.startswith("/Admin/") else [])


def test_site_name_in_another_letter_case_names_nothing(tmp_path, caplog):
    _site_with_names_in_mixed_case(tmp_path, caplog)
    (tmp_path / "site.page.get.py").write_text(HOME_PAGE)
    client = cylinder.get_app(lambda request: (tmp_path, "SITE"), log_handler=caplog.handler).test_client()

    assert client.get("/").status_code == 500
    assert client.get("/Admin/Report").status_code == 500
    assert "app_map() returns a site_name that names nothing in" in caplog.text


def test_name_is_found_where_its_other_spelling_exists_too(tmp_path, caplog):
    client = _site_with_names_in_mixed_case(tmp_path, caplog)
    # Where the filesystem tells letter case apart, these are two files. Where it does not, the second
    # line writes to the first file. Either way the first name is the one on disk.
    (tmp_path / "site" / "aB.txt").write_text("first")
    (tmp_path / "site" / "Ab.txt").write_text("second")

    assert client.get("/aB.txt").status_code == 200


def test_filesystem_is_only_asked_about_names_that_a_directory_lists(tmp_path, caplog, monkeypatch):
    # A filesystem can find a file by more spellings than the one its directory lists: in another letter
    # case, by a short name on windows, with a dot added to the end. None of them can match when a name
    # from a URL only ever reaches the filesystem after it was found in a listing.
    client = _site_with_names_in_mixed_case(tmp_path, caplog)
    asked = _record_calls(
        monkeypatch,
        *((os, name) for name in ("stat", "lstat", "scandir", "listdir")),
        *((os.path, name) for name in ("isfile", "isdir", "exists", "realpath")),
    )

    for url in ("/ADMIN/Logo.txt", "/Admin/LOGO.TXT", "/Admin/REPORT", "/Admin/2024/NOTES.TXT."):
        assert client.get(url).status_code == 404, url

    assert asked
    assert [path for path in asked if re.search("ADMIN|LOGO|REPORT|NOTES", path)] == []


def _symlink_or_skip(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        if os.name != "nt":
            raise
        pytest.skip("this account may not make symbolic links")


def test_nothing_is_reached_through_a_symbolic_link(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "elsewhere/notes.txt": "notes",
        "elsewhere/page.page.get.py": HOME_PAGE,
        "elsewhere/hook.py": _hook("linked-hook"),
        "site.tree.get.py": FILE_SERVER,
        "site/plain.txt": "plain",
    })
    _symlink_or_skip(tmp_path / "site" / "notes.txt", tmp_path / "elsewhere" / "notes.txt")
    _symlink_or_skip(tmp_path / "site" / "linked", tmp_path / "elsewhere")
    _symlink_or_skip(tmp_path / "site" / "page.page.get.py", tmp_path / "elsewhere" / "page.page.get.py")
    _symlink_or_skip(tmp_path / "site.hook.early.py", tmp_path / "elsewhere" / "hook.py")

    response = client.get("/plain.txt")
    assert (response.text, response.headers.getlist("Ran")) == ("plain", [])
    for url in ("/notes.txt", "/linked/notes.txt", "/page", "/linked/page"):
        assert client.get(url).status_code == 404, url


@pytest.mark.skipif(os.name != "nt", reason="only windows has junctions")
def test_nothing_is_reached_through_a_junction(tmp_path, caplog):
    import _winapi

    files = {"elsewhere/notes.txt": "notes", "site.tree.get.py": FILE_SERVER, "site/plain.txt": "plain"}
    client = _site_of(tmp_path, caplog, files)
    _winapi.CreateJunction(str(tmp_path / "elsewhere"), str(tmp_path / "site" / "joined"))

    assert client.get("/plain.txt").text == "plain"
    assert client.get("/joined/notes.txt").status_code == 404


def _client_for_site(caplog, site_dir, site_name):
    return cylinder.get_app(lambda request: (site_dir, site_name), log_handler=caplog.handler).test_client()


def test_site_dir_names_the_directories_on_the_way_to_the_site_in_any_spelling(tmp_path, caplog):
    files = {"group/site.page.get.py": HOME_PAGE, "group/site.tree.get.py": FILE_SERVER, "group/site/logo.txt": "logo"}
    _site_of(tmp_path, caplog, files)

    for site_dir in (tmp_path / "group", tmp_path / "group" / ".." / "group"):
        client = _client_for_site(caplog, site_dir, "site")
        assert client.get("/").text == "home", site_dir
        assert client.get("/logo.txt").text == "logo", site_dir


def test_site_dir_can_be_reached_through_a_link(tmp_path, caplog):
    _site_of(tmp_path, caplog, {"real/site.page.get.py": HOME_PAGE})
    _symlink_or_skip(tmp_path / "linked", tmp_path / "real")

    assert _client_for_site(caplog, tmp_path / "linked", "site").get("/").text == "home"


# A webapp is looked up by its name in the listing of site_dir. Most of these are paths that lead to a
# home page in the site below, and none is the name of anything that webapps lists.
SITE_NAMES_THAT_NAME_NOTHING = ["group/site", "group\\site", "site/", "./site", "../webapps/site", "", ".", "..", "site."]


@pytest.mark.parametrize("site_name", SITE_NAMES_THAT_NAME_NOTHING, ids=repr)
def test_site_name_that_names_nothing_in_site_dir_is_an_error_that_names_it(tmp_path, caplog, site_name):
    # Such a name, misspelled or a path, found nothing. Every URL was a 404, with nothing in the log to say why.
    _site_of(tmp_path, caplog, {
        "webapps.page.get.py": HOME_PAGE,
        "webapps/site.page.get.py": HOME_PAGE,
        "webapps/group/site.page.get.py": HOME_PAGE,
    })
    assert _client_for_site(caplog, tmp_path / "webapps", "site").get("/").text == "home"

    client = _client_for_site(caplog, tmp_path / "webapps", site_name)

    assert client.get("/").status_code == 500
    assert client.post("/anything").status_code == 500
    assert "app_map() returns a site_name that names nothing in" in caplog.text
    assert f": {site_name!r}\n" in caplog.text


def test_site_name_that_is_an_absolute_path_names_nothing(tmp_path, caplog):
    _site_of(tmp_path, caplog, {"webapps/site.page.get.py": HOME_PAGE, "elsewhere/site.page.get.py": HOME_PAGE})

    client = _client_for_site(caplog, tmp_path / "webapps", str(tmp_path / "elsewhere" / "site"))

    assert client.get("/").status_code == 500
    assert "app_map() returns a site_name that names nothing in" in caplog.text


def test_site_name_can_be_a_path(tmp_path, caplog):
    _site_of(tmp_path, caplog, {"site/users.page.get.py": HOME_PAGE})

    assert _client_for_site(caplog, tmp_path, pathlib.Path("site")).get("/users").text == "home"


# What app_map() could return that is not (site_dir, site_name) or (site_dir, site_name, extras), each as a
# function of the directory that the site is in, with the types that the log then names.
WRONG_RETURNS_OF_APP_MAP = {
    "a fourth value": (lambda site_dir: (site_dir, "site", {}, "one more"), "['str', 'str', 'dict', 'str']"),
    "one value": (lambda site_dir: (site_dir,), "['str']"),
    "no value": (lambda site_dir: (), "[]"),
    "the path of the site alone": (lambda site_dir: site_dir, "str"),
    # each letter of it would be taken for a value
    "a str of two letters": (lambda site_dir: "ab", "str"),
    "nothing": (lambda site_dir: None, "NoneType"),
    # None is what a lookup returns that has no webapp for the request
    "a site_name that is None": (lambda site_dir: (site_dir, None), "['str', 'NoneType']"),
    "a site_dir that is None": (lambda site_dir: (None, "site"), "['NoneType', 'str']"),
    "a site_dir that is bytes": (lambda site_dir: (site_dir.encode(), "site"), "['bytes', 'str']"),
    "extras that are a list": (lambda site_dir: (site_dir, "site", ["db"]), "['str', 'str', 'list']"),
    "extras that are a str": (lambda site_dir: (site_dir, "site", "db"), "['str', 'str', 'str']"),
}


@pytest.mark.parametrize("returned, got", WRONG_RETURNS_OF_APP_MAP.values(), ids=WRONG_RETURNS_OF_APP_MAP)
def test_app_map_that_returns_anything_but_a_site_and_its_extras_is_an_error(tmp_path, caplog, returned, got):
    _site_of(tmp_path, caplog, {"site.page.get.py": HOME_PAGE})
    app = cylinder.get_app(lambda request: returned(str(tmp_path)), log_handler=caplog.handler)

    assert app.test_client().get("/").status_code == 500
    # the log says what app_map() must return, and the types of what it returned
    assert "app_map() must return (site_dir, site_name) or (site_dir, site_name, extras)" in caplog.text
    assert f"got {got}\n" in caplog.text


@pytest.mark.parametrize("returned", [
    lambda site_dir: [site_dir, "site"],
    lambda site_dir: (site_dir, "site", None),
    lambda site_dir: (site_dir, "site", {}),
    lambda site_dir: (pathlib.Path(site_dir), pathlib.Path("site"), {"db": "a database"}),
], ids=["a list", "extras that are None", "extras that are empty", "paths"])
def test_app_map_returns_a_site_with_or_without_extras(tmp_path, caplog, returned):
    _site_of(tmp_path, caplog, {"site.page.get.py": HOME_PAGE})
    app = cylinder.get_app(lambda request: returned(str(tmp_path)), log_handler=caplog.handler)

    assert app.test_client().get("/").text == "home"


def test_webapps_in_different_directories_differ_in_site_dir_as_the_guide_shows(tmp_path, caplog):
    _site_of(tmp_path, caplog, {
        "my_webapps/customers/foo.page.get.py": 'def main():\n    return "foo"\n',
        "my_webapps/internal/bar.page.get.py": 'def main():\n    return "bar"\n',
    })
    sites = {
        "foo.com": (tmp_path / "my_webapps" / "customers", "foo"),
        "bar.com": (tmp_path / "my_webapps" / "internal", "bar"),
    }
    app = cylinder.get_app(lambda request: sites.get(request.host, sites["bar.com"]), log_handler=caplog.handler)

    hosts = ("foo.com", "bar.com", "other.com")
    assert [app.test_client().get("/", base_url=f"http://{host}").text for host in hosts] == ["foo", "bar", "bar"]


def test_site_dir_that_is_not_a_directory_is_an_error_that_names_it(tmp_path, caplog):
    # A relative site_dir that is read from another working directory finds nothing. Every URL was a 404,
    # with nothing in the log to say why.
    (tmp_path / "a_file").write_text("")

    for site_dir in (tmp_path / "missing", tmp_path / "a_file"):
        caplog.clear()
        client = _client_for_site(caplog, site_dir, "site")
        assert client.get("/").status_code == 500, site_dir
        assert client.post("/anything").status_code == 500, site_dir
        assert "app_map() returns a site_dir that is not a directory" in caplog.text
        assert site_dir.name in caplog.text


SITE_WITH_ONE_SPELLING_PER_URL = {
    "site.page.get.py": HOME_PAGE,
    "site/users.page.get.py": 'def main():\n    return "users"\n',
    "site/users/{user_id}.page.get.py": 'def main(user_id):\n    return "user " + user_id\n',
    "site/a/b.page.get.py": 'def main():\n    return "b"\n',
    "site/logo.txt": "logo",
    "site/logo.txt.page.get.py": FILE_SERVER,
    "site/øl.page.get.py": 'def main():\n    return "beer"\n',
}


def test_url_in_its_own_spelling_is_served(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, SITE_WITH_ONE_SPELLING_PER_URL)

    assert client.get("/").text == "home"
    assert client.get("/users").text == "users"
    assert client.get("/users/1").text == "user 1"
    assert client.get("/a/b").text == "b"
    assert client.get("/logo.txt").text == "logo"
    assert client.get("/øl").text == "beer"
    # a server may pass the root of the site as an empty path, and the test client passes a path that it
    # is given without a slash at the start as it is
    assert client.get("/", environ_overrides={"PATH_INFO": ""}).text == "home"
    assert client.get("users").text == "users"


@pytest.mark.parametrize("path", [
    "/users/",  # a slash at the end
    "/a//b",  # a slash too many
    "//users",  # the same at the start, where werkzeug has already merged them in request.path
    "/./users",
    "/a/./b",
    "/a/../b",  # ".." is left out and not followed, so this would have been /a/b
    "/users/../users",  # and this would have been the user named "users"
    "/../users",  # nothing is above the site to step back to
    "/\\users",  # a backslash, which is a separator on windows
    "/users\\1",
    "/logo.txt/",
    "/users/1/",
])
def test_url_in_any_other_spelling_is_not_found(tmp_path, caplog, path):
    client = _site_of(tmp_path, caplog, SITE_WITH_ONE_SPELLING_PER_URL)

    # the path is set as a server sets it, because the test client reads "//users" as the name of a host
    response = client.get("/", environ_overrides={"PATH_INFO": path})

    assert response.status_code == 404
    assert client.post("/", environ_overrides={"PATH_INFO": path}).status_code == 404


def test_byte_in_a_path_that_is_not_utf8_is_read_as_the_replacement_character(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, SITE_WITH_ONE_SPELLING_PER_URL)

    # a server passes the bytes of a path as latin-1 text, so this is the one byte FF, which is not UTF-8
    response = client.get("/", environ_overrides={"PATH_INFO": "/users/\xff"})

    assert (response.status_code, response.text) == (200, "user \N{REPLACEMENT CHARACTER}")


def test_server_that_leaves_the_path_out_is_asking_for_the_root(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, SITE_WITH_ONE_SPELLING_PER_URL)
    # a server may leave out a variable whose value would be empty, and the test client always sets this one
    environ = werkzeug.test.create_environ()
    del environ["PATH_INFO"]

    body, status, _ = werkzeug.test.run_wsgi_app(client.application, environ, buffered=True)

    assert (status, b"".join(body)) == ("200 OK", b"home")


def test_hooks_and_error_handlers_still_answer_for_a_url_in_another_spelling(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, SITE_WITH_ONE_SPELLING_PER_URL | {
        "site.hook.early.py": _hook("root-early", 'abort(401) if "anonymous" in request.args else None\n    return response'),
        "site/users.hook.early.py": _hook("users-early"),
        "site.hook.late.py": _hook("root-late"),
        "site.404.py": 'def main():\n    return "no such page"\n',
    })

    response = client.get("/users/")

    assert (response.status_code, response.text) == (404, "no such page")
    # the hooks on the way to the page it resembles ran, and only the page did not
    assert response.headers.getlist("Ran") == ["root-early", "users-early", "root-late"]
    # so a hook that turns a visitor away still answers first
    assert client.get("/users/?anonymous=1").status_code == 401


def test_tree_handler_does_not_serve_a_url_in_another_spelling(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": PAGE_THAT_SHOWS_REMAINDER})

    assert client.get("/a/b").text == "saw a/b"
    for path in ("/a//b", "/a/b/", "/a/./b"):
        assert client.get(path).status_code == 404, path


REDIRECT_HOOK_FROM_THE_HOOKS_GUIDE = """
from urllib.parse import quote

def main(request, response, abort):
    tidy = "/" + "/".join(part for part in request.path.split("/") if part)
    if request.path != tidy:
        query = request.query_string.decode()
        abort(308, quote(tidy) + (f"?{query}" if query else ""))
    return response
"""


def test_redirect_hook_from_the_hooks_guide_sends_a_stray_slash_to_the_page(tmp_path, caplog):
    files = SITE_WITH_ONE_SPELLING_PER_URL | {"site.hook.early.py": REDIRECT_HOOK_FROM_THE_HOOKS_GUIDE}
    client = _site_of(tmp_path, caplog, files)

    redirect = client.get("/users/")
    assert (redirect.status_code, redirect.headers["Location"]) == (308, "/users")
    assert client.get("/a//b/?page=2").headers["Location"] == "/a/b?page=2"
    assert client.get("/users/", follow_redirects=True).text == "users"
    # a URL in its own spelling is left alone, and one that the hook does not tidy is still not found
    assert client.get("/users").text == "users"
    assert client.get("/a/./b").status_code == 404


def test_redirect_hook_from_the_hooks_guide_never_sends_a_visitor_to_another_site(tmp_path, caplog):
    files = SITE_WITH_ONE_SPELLING_PER_URL | {"site.hook.early.py": REDIRECT_HOOK_FROM_THE_HOOKS_GUIDE}
    client = _site_of(tmp_path, caplog, files)

    # A browser reads a Location that starts with two slashes, or with a slash and a backslash, as another
    # site, and it drops a tab or a line break from a URL. request.path has all of them as they were
    # before the client encoded them, so the hook has to encode the path again.
    for path in ("/%09/evil.example/", "/%0A/evil.example/", "/%5Cevil.example/", "/%09%5Cevil.example/"):
        assert client.get(path).headers["Location"].startswith("/%"), path
    # a "?" and a "#" that were sent encoded stay part of the path
    assert client.get("/a%3Fb/").headers["Location"] == "/a%3Fb"
    assert client.get("/a%23b/?page=2").headers["Location"] == "/a%23b?page=2"
    assert client.get("/%C3%B8l/", follow_redirects=True).text == "beer"


PAGE_THAT_SHOWS_THE_BODY = (
    "def main(request):\n"
    '    return f"form {request.form.get(\'name\')}, bytes {len(request.get_data())}"\n'
)


def test_early_hook_that_reads_the_body_fails_and_the_log_says_why(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site.hook.early.py": "def main(request):\n    request.form\n"})

    assert client.post("/", data={"name": "Ada"}).status_code == 500
    assert "shallow=True" in caplog.text
    assert "site.hook.early.py" in caplog.text


def test_app_map_cannot_read_the_body(caplog):
    app = cylinder.get_app(lambda request: (request.form, "site"), log_handler=caplog.handler)

    assert app.test_client().post("/", data={"name": "Ada"}).status_code == 500
    assert "shallow=True" in caplog.text


def test_early_hook_that_opts_in_reads_the_body_and_the_next_one_is_shallow_again(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": (
            "def main(request, response):\n"
            "    request.shallow = False\n"
            "    request.form\n"
            "    return response\n"
        ),
        "site/users.hook.early.py": (
            "def main(request, response):\n"
            '    response.headers["Shallow-Again"] = str(request.shallow)\n'
            "    return response\n"
        ),
        "site/users.page.post.py": PAGE_THAT_SHOWS_THE_BODY,
    })

    response = client.post("/users", data={"name": "Ada"})
    assert response.headers["Shallow-Again"] == "True"
    # the page is given the form that the hook parsed, and parsing it used up the bytes of the body
    assert response.text == "form Ada, bytes 0"


def test_body_that_a_hook_parsed_as_json_is_still_there_for_the_page(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": (
            "def main(request, response):\n"
            "    request.shallow = False\n"
            "    request.get_json()\n"
            "    return response\n"
        ),
        "site.page.post.py": 'def main(request):\n    return f"{request.get_json()} {request.get_data()}"\n',
    })

    assert client.post("/", json={"name": "Ada"}).text == """{'name': 'Ada'} b'{"name": "Ada"}'"""


@pytest.mark.parametrize("reader", ["site.404.py", "site.hook.late.py"])
def test_error_handler_or_late_hook_that_reads_the_body_fails_and_the_log_says_why(tmp_path, caplog, reader):
    client = _site_of(tmp_path, caplog, {reader: "def main(request):\n    request.form\n"})

    assert client.post("/", data={"name": "Ada"}).status_code == 500
    assert "shallow=True" in caplog.text
    assert reader in caplog.text


def test_late_hook_that_reads_the_body_fails_on_a_request_that_a_page_served_too(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.page.post.py": HOME_PAGE,
        "site.hook.late.py": "def main(request):\n    request.get_data()\n",
    })

    # so such a hook fails the first time it runs, and not the first time a visitor is turned away
    assert client.post("/", data={"name": "Ada"}).status_code == 500
    assert "shallow=True" in caplog.text


def test_error_handler_and_late_hook_that_opt_in_read_the_body_of_a_request_that_was_turned_away(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site.hook.early.py": "def main(abort):\n    abort(401)\n",
        "site.401.py": (
            "def main(request):\n"
            "    request.shallow = False\n"
            '    return "handler saw " + request.form["name"]\n'
        ),
        "site.hook.late.py": (
            "def main(request, response):\n"
            '    response.headers["Shallow-Again"] = str(request.shallow)\n'
            "    request.shallow = False\n"
            '    response.headers["Late-Hook-Saw"] = request.form["name"]\n'
            "    return response\n"
        ),
    })

    response = client.post("/", data={"name": "Ada"})
    assert (response.status_code, response.text) == (401, "handler saw Ada")
    assert response.headers["Shallow-Again"] == "True"
    assert response.headers["Late-Hook-Saw"] == "Ada"


def test_error_handler_and_late_hook_are_given_what_the_page_handler_read(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/form.page.post.py": "def main(request, abort):\n    request.form\n    abort(400)\n",
        "site/json.page.post.py": "def main(request, abort):\n    request.get_json()\n    abort(400)\n",
        "site/form.400.py": 'def main(request):\n    return "you sent " + request.form["name"]\n',
        "site/json.400.py": (
            "def main(request):\n"
            '    return f"you sent {request.get_json()[\'name\']} in {len(request.get_data())} bytes"\n'
        ),
        "site.hook.late.py": (
            "def main(request, response):\n"
            '    response.headers["Late-Hook-Is-Shallow"] = str(request.shallow)\n'
            '    response.headers["Late-Hook-Saw"] = (request.get_json(silent=True) or request.form)["name"]\n'
            "    return response\n"
        ),
    })

    form = client.post("/form", data={"name": "Ada"})
    assert (form.status_code, form.text, form.headers["Late-Hook-Saw"]) == (400, "you sent Ada", "Ada")
    json_response = client.post("/json", json={"name": "Ada"})
    assert (json_response.status_code, json_response.text) == (400, "you sent Ada in 15 bytes")
    assert (json_response.headers["Late-Hook-Saw"], json_response.headers["Late-Hook-Is-Shallow"]) == ("Ada", "True")


CSRF_HOOK_FROM_THE_HANDLERS_GUIDE = """
import hmac

def main(request, response, abort, session):
    if "user" not in session:
        abort(302, "/login")
    if request.method == "POST":
        request.shallow = False  # this visitor is signed in, so the form may be read
        sent = request.form.get("csrf_token", "")
        if not hmac.compare_digest(sent.encode(), session["csrf_token"].encode()):
            abort(403)
    return response
"""


def test_csrf_hook_from_the_handlers_guide_reads_the_form_of_a_signed_in_visitor_only(tmp_path, caplog):
    session = {}
    client = _site_of(tmp_path, caplog, {
        "site/account.hook.early.py": CSRF_HOOK_FROM_THE_HANDLERS_GUIDE,
        "site/account.page.get.py": HOME_PAGE,
        "site/account.page.post.py": 'def main(request):\n    return "saved " + request.form["name"]\n',
    }, extras={"session": session})

    assert client.post("/account", data={"name": "Ada"}).headers["Location"] == "/login"
    session.update(user="ada", csrf_token="t0ken")
    assert client.get("/account").text == "home"
    assert client.post("/account", data={"name": "Ada"}).status_code == 403
    assert client.post("/account", data={"name": "Ada", "csrf_token": "tøken"}).status_code == 403
    # the page handler reads the form that the hook has parsed
    assert client.post("/account", data={"name": "Ada", "csrf_token": "t0ken"}).text == "saved Ada"


ADMIN_TOKEN_HOOK_FROM_THE_HOOKS_GUIDE = """
import hmac

def main(request, response, abort, config):
    supplied = request.headers.get("X-Admin-Token", "")
    if not hmac.compare_digest(supplied.encode(), config["admin_token"].encode()):
        abort(401)
    return response
"""


def test_token_hook_from_the_hooks_guide_turns_away_every_token_but_the_right_one(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/admin.hook.early.py": ADMIN_TOKEN_HOOK_FROM_THE_HOOKS_GUIDE,
        "site/admin.page.get.py": HOME_PAGE,
    }, extras={"config": {"admin_token": "s3cret"}})

    assert client.get("/admin").status_code == 401
    assert client.get("/admin", headers={"X-Admin-Token": "wrong"}).status_code == 401
    # compare_digest() raises for a str that is not ASCII, which a client is free to send
    assert client.get("/admin", headers={"X-Admin-Token": "s3crét"}).status_code == 401
    assert client.get("/admin", headers={"X-Admin-Token": "s3cret"}).text == "home"


@pytest.mark.parametrize(("handler_for_500", "status"), [
    ('def main(abort):\n    abort(302, "/sorry")\n', 302),
    ("def main(abort):\n    abort(503)\n", 503),
    ('def main():\n    return "sorry"\n', 500),
    ("def main():\n    1 / 0\n", 500),
])
def test_500_handler_has_the_last_word_when_it_answers_for_a_failing_error_handler(
    tmp_path, caplog, handler_for_500, status
):
    # the 404 handler raises, which is a 500 error, and what the 500 handler aborts with is final
    files = {"site.404.py": "def main():\n    1 / 0\n", "site.500.py": handler_for_500}

    assert _site_of(tmp_path, caplog, files).get("/missing").status_code == status


SHOW_USER = 'def main(user_id):\n    return "user " + user_id\n'


def test_placeholder_stands_for_one_segment_and_passes_it_by_name(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users/{user_id}.page.get.py": SHOW_USER})

    assert client.get("/users/123").text == "user 123"
    assert client.get("/users/ada%20lovelace").text == "user ada lovelace"
    # exactly one segment: not none, and not two
    assert client.get("/users").status_code == 404
    assert client.get("/users/123/extra").status_code == 404


def test_placeholders_nest_and_reach_hooks_and_error_handlers(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/users/{user_id}.hook.early.py": (
            'def main(response, user_id):\n    response.headers["Hook-Saw"] = user_id\n    return response\n'
        ),
        "site/users/{user_id}.404.py": 'def main(user_id):\n    return "nothing there for " + user_id\n',
        "site/users/{user_id}/posts/{post_id}.page.get.py": (
            'def main(user_id, post_id, remainder):\n    return f"{user_id} {post_id} {remainder}"\n'
        ),
    })

    response = client.get("/users/7/posts/42")
    assert (response.text, response.headers["Hook-Saw"]) == ("7 42 []", "7")

    response = client.get("/users/7/missing")
    assert (response.status_code, response.text) == (404, "nothing there for 7")
    assert response.headers["Hook-Saw"] == "7"


def test_name_of_its_own_wins_over_a_placeholder(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/users/{user_id}.page.get.py": SHOW_USER,
        "site/users/{user_id}/posts.page.get.py": 'def main(user_id):\n    return "posts of " + user_id\n',
        "site/users/me.page.get.py": 'def main():\n    return "me"\n',
        "site/users/me/settings.page.get.py": 'def main():\n    return "settings"\n',
        "site/users/admin.hook.early.py": _hook("admin-hook"),
        "site/users/logo.png": "png",
        "site/users/logo.png.page.get.py": FILE_SERVER,
    })

    assert client.get("/users/me").text == "me"
    assert client.get("/users/logo.png").text == "png"
    assert client.get("/users/3/posts").text == "posts of 3"
    # only the whole name counts: logo.png is not a file for "logo", and "ME" is not "me"
    assert client.get("/users/logo").text == "user logo"
    assert client.get("/users/ME").text == "user ME"
    # there is no going back to the placeholder when the name of its own leads nowhere
    assert client.get("/users/me/posts").status_code == 404
    # A hook is enough to make a name a segment's own. If it were not, the placeholder would answer
    # for /users/admin without the hook that was written for that URL.
    response = client.get("/users/admin")
    assert (response.status_code, response.headers.getlist("Ran")) == (404, ["admin-hook"])


def test_segment_spelled_like_a_placeholder_is_a_value_like_any_other(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users/{user_id}.page.get.py": SHOW_USER})

    assert client.get("/users/%7Buser_id%7D").text == "user {user_id}"
    assert client.get("/users/%7Bother%7D").text == "user {other}"


def test_name_with_braces_that_is_not_a_placeholder_is_an_ordinary_name(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/{not-a-name}.page.get.py": HOME_PAGE,
        "site/{open.page.get.py": HOME_PAGE,
        "site/close}.page.get.py": HOME_PAGE,
    })

    # what is in the braces could not be the name of a parameter
    assert client.get("/%7Bnot-a-name%7D").text == "home"
    # and a brace at one end only does not make a placeholder
    assert client.get("/%7Bopen").text == client.get("/close%7D").text == "home"
    assert client.get("/123").status_code == 404


def test_tree_handler_named_with_a_placeholder_gets_the_value_and_the_rest(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/files/{bucket}.tree.get.py": 'def main(bucket, remainder):\n    return bucket + ": " + "/".join(remainder)\n',
    })

    assert client.get("/files/photos").text == "photos: "
    assert client.get("/files/photos/2024/a.jpg").text == "photos: 2024/a.jpg"


def test_static_file_in_a_placeholder_directory_is_served_for_every_value(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": FILE_SERVER, "site/users/{user_id}/badge.txt": "badge"})

    assert client.get("/users/1/badge.txt").text == client.get("/users/2/badge.txt").text == "badge"
    assert client.get("/users/1").status_code == 404


def test_two_placeholders_in_one_directory_are_an_error(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {
        "site/users/{user_id}.page.get.py": SHOW_USER,
        "site/users/{name}/posts.page.get.py": HOME_PAGE,
        "site/users/me.page.get.py": HOME_PAGE,
    })

    assert client.get("/users/123").status_code == 500
    assert "{name}, {user_id}" in caplog.text
    # a segment with a name of its own is not held up by them
    assert client.get("/users/me").text == "home"


PLACEHOLDERS_THAT_ARE_REFUSED = {
    "two in one directory": {"site/users/{a}.page.get.py": HOME_PAGE, "site/users/{b}.page.get.py": HOME_PAGE},
    "one with the name of a parameter": {"site/users/{request}.page.get.py": HOME_PAGE},
}


@pytest.mark.parametrize("files", PLACEHOLDERS_THAT_ARE_REFUSED.values(), ids=PLACEHOLDERS_THAT_ARE_REFUSED)
def test_placeholder_that_is_refused_is_answered_by_the_error_handler_and_the_late_hooks_above_it(tmp_path, caplog, files):
    above = {
        "site.hook.early.py": _hook("root-early"),
        "site.hook.late.py": _hook("root-late"),
        "site/users.hook.late.py": _hook("users-late"),
        "site.500.py": SORRY_500_HANDLER,
    }
    client = _site_of(tmp_path, caplog, above | files)

    response = client.get("/users/1")

    # the error handler of the site answers, and not werkzeug's page
    assert (response.status_code, response.text) == (500, "sorry")
    # The placeholder is refused before any hook has run, so no early hook has. The late hooks of the
    # directories above the one that it is in run on the answer, as they do for any error.
    assert response.headers.getlist("Ran") == ["users-late", "root-late"]


FILE_AND_A_412_HANDLER = {
    "site.tree.get.py": FILE_SERVER,
    "site/file.txt": "the file",
    "site.412.py": 'def main():\n    return "not the file that you have"\n',
}
#: what is sent without a Range header and with one, as (headers, status, body)
WHOLE_AND_PART = [({}, 200, "the file"), ({"Range": "bytes=4-"}, 206, "file")]


# "*" stands for whatever file is there
@pytest.mark.parametrize("if_match", ["{etag}", '"another", {etag}', "*"])
@pytest.mark.parametrize(("range_header", "status", "body"), WHOLE_AND_PART)
def test_static_file_is_sent_if_its_if_match_holds(tmp_path, caplog, if_match, range_header, status, body):
    client = _site_of(tmp_path, caplog, FILE_AND_A_412_HANDLER)
    etag = client.get("/file.txt").headers["ETag"]

    response = client.get("/file.txt", headers={"If-Match": if_match.format(etag=etag), **range_header})

    assert (response.status_code, response.text) == (status, body)


# If-Match takes a weak tag for another one than the strong tag that a file has
@pytest.mark.parametrize("if_match", ['"another"', "W/{etag}"])
@pytest.mark.parametrize(("range_header", "status", "body"), WHOLE_AND_PART)
def test_static_file_whose_if_match_fails_is_a_412_and_no_part_of_the_file(
    tmp_path, caplog, if_match, range_header, status, body
):
    client = _site_of(tmp_path, caplog, FILE_AND_A_412_HANDLER)
    unconditional = client.get("/file.txt", headers=range_header)
    assert (unconditional.status_code, unconditional.text) == (status, body)

    response = client.get("/file.txt", headers={"If-Match": if_match.format(etag=unconditional.headers["ETag"]), **range_header})

    # an error like any other: its handler answers, and nothing that describes the file is on it
    assert (response.status_code, response.text) == (412, "not the file that you have")
    assert "ETag" not in response.headers
    assert "Content-Range" not in response.headers


def _seconds_after_last_modified(response, seconds):
    """Return the HTTP date that is so many seconds after the Last-Modified of a response."""
    last_modified = email.utils.parsedate_to_datetime(response.headers["Last-Modified"])
    return email.utils.format_datetime(last_modified + datetime.timedelta(seconds=seconds), usegmt=True)


# the date that the file has, and a later one
@pytest.mark.parametrize("seconds", [0, 60])
@pytest.mark.parametrize(("range_header", "status", "body"), WHOLE_AND_PART)
def test_static_file_is_sent_if_it_is_unmodified_since(tmp_path, caplog, seconds, range_header, status, body):
    client = _site_of(tmp_path, caplog, FILE_AND_A_412_HANDLER)
    since = _seconds_after_last_modified(client.get("/file.txt"), seconds)

    response = client.get("/file.txt", headers={"If-Unmodified-Since": since, **range_header})

    assert (response.status_code, response.text) == (status, body)


@pytest.mark.parametrize(("range_header", "status", "body"), WHOLE_AND_PART)
def test_static_file_that_is_modified_since_is_a_412_and_no_part_of_the_file(
    tmp_path, caplog, range_header, status, body
):
    client = _site_of(tmp_path, caplog, FILE_AND_A_412_HANDLER)
    unconditional = client.get("/file.txt", headers=range_header)
    assert (unconditional.status_code, unconditional.text) == (status, body)
    a_second_before = _seconds_after_last_modified(unconditional, -1)

    response = client.get("/file.txt", headers={"If-Unmodified-Since": a_second_before, **range_header})

    assert (response.status_code, response.text) == (412, "not the file that you have")
    assert "Last-Modified" not in response.headers
    assert "Content-Range" not in response.headers


def test_if_unmodified_since_counts_only_as_a_date_and_without_an_if_match(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, FILE_AND_A_412_HANDLER)
    unconditional = client.get("/file.txt")
    etag = unconditional.headers["ETag"]
    a_second_before = _seconds_after_last_modified(unconditional, -1)
    a_minute_after = _seconds_after_last_modified(unconditional, 60)

    # the HTTP standard has a server pass over the header where it is not a date, and beside an If-Match
    not_a_date = client.get("/file.txt", headers={"If-Unmodified-Since": "last tuesday"})
    beside_one_that_holds = client.get("/file.txt", headers={"If-Unmodified-Since": a_second_before, "If-Match": etag})
    beside_one_that_fails = client.get(
        "/file.txt", headers={"If-Unmodified-Since": a_minute_after, "If-Match": '"another"'}
    )

    assert [not_a_date.status_code, beside_one_that_holds.status_code] == [200, 200]
    assert beside_one_that_fails.status_code == 412


@pytest.mark.parametrize("name", ["request", "response", "abort", "logger", "remainder", "e", "request_id", "db"])
def test_placeholder_with_the_name_of_another_parameter_is_an_error(tmp_path, caplog, name):
    placeholder = "{" + name + "}"
    client = _site_of(tmp_path, caplog, {f"site/{placeholder}.page.get.py": HOME_PAGE}, extras={"db": "a database"})

    assert client.get("/123").status_code == 500
    assert f"{placeholder} in" in caplog.text


@pytest.mark.parametrize("name", ["request", "response", "abort", "logger", "remainder", "e", "request_id"])
def test_extra_parameter_with_the_name_of_one_of_cylinders_own_is_an_error(tmp_path, caplog, name):
    # the page asks for none of them: the name is refused, and not only where it is used
    client = _site_of(tmp_path, caplog, {"site.page.get.py": HOME_PAGE}, extras={name: "from app_map", "db": "a database"})

    assert client.get("/").status_code == 500
    assert f"app_map() returns an extra parameter named {name!r}" in caplog.text
    assert "has the name of another parameter" in caplog.text


def test_extra_parameters_are_passed_beside_cylinders_own(tmp_path, caplog):
    page = "def main(request, remainder, e, db, cache):\n    return f'{request.method} {remainder} {e} {db} {cache}'\n"
    client = _site_of(tmp_path, caplog, {"site.tree.get.py": page}, extras={"db": "a database", "cache": "a cache"})

    assert client.get("/a/b").text == "GET ['a', 'b'] None a database a cache"


def test_same_placeholder_name_twice_on_one_path_is_an_error(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/{item}/{item}.page.get.py": 'def main(item):\n    return item\n'})

    assert client.get("/1/2").status_code == 500
    # the second {item} has the name of a parameter that the first one already is
    assert "{item} in" in caplog.text
    assert "has the name of another parameter" in caplog.text


JSON_API_FROM_THE_GUIDE = {
    "site/API.hook.late.py": (
        'def main(response):\n    response.content_type = "application/json"\n    return response\n'
    ),
    "site/API.404.py": (
        "import json\n\ndef main(e):\n"
        '    return json.dumps({"error": e.name, "detail": e.description, "status": e.code})\n'
    ),
    "site/API/users.page.get.py": "import json\n\ndef main(users):\n    return json.dumps(list(users.values()))\n",
    "site/API/users.page.post.py": (
        "import json\n\ndef main(request, response, abort, users):\n"
        "    body = request.get_json(silent=True)\n"
        '    if not isinstance(body, dict) or "name" not in body:\n'
        '        abort(400, "A JSON object with a name is required")\n\n'
        "    user_id = str(len(users) + 1)\n"
        '    users[user_id] = {"id": user_id, "name": body["name"]}\n\n'
        "    response.status_code = 201\n"
        '    response.headers["Location"] = f"/API/users/{user_id}"\n'
        "    return json.dumps(users[user_id])\n"
    ),
    "site/API/users/{user_id}.page.get.py": (
        "import json\n\ndef main(user_id, abort, users):\n"
        "    if user_id not in users:\n        abort(404)\n\n"
        "    return json.dumps(users[user_id])\n"
    ),
}
NESTED_RESOURCES_FROM_THE_GUIDE = {
    "site/API/users/{user_id}.hook.early.py": (
        "def main(response, user_id, abort, users):\n"
        "    if user_id not in users:\n        abort(404)\n    return response\n"
    ),
    "site/API/users/{user_id}/posts/{post_id}.page.get.py": (
        "import json\n\ndef main(user_id, post_id, abort, posts):\n"
        "    post = posts.get(post_id)\n"
        '    if post is None or post["user"] != user_id:\n        abort(404)\n\n'
        "    return json.dumps(post)\n"
    ),
}


def test_json_api_from_the_guide_answers_as_the_guide_says(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, JSON_API_FROM_THE_GUIDE, extras={"users": {}})

    created = client.post("/API/users", json={"name": "Ada"})
    assert (created.status_code, created.headers["Location"]) == (201, "/API/users/1")
    assert client.get("/API/users").get_json() == [{"id": "1", "name": "Ada"}]
    assert client.get("/API/users/1").get_json() == {"id": "1", "name": "Ada"}

    missing = client.get("/API/users/99")
    assert (missing.status_code, missing.get_json()["error"]) == (404, "Not Found")
    # nobody wrote a file for this URL, and no handler has to turn it down
    assert client.get("/API/users/1/extra").status_code == 404

    assert client.post("/API/users", data="{").status_code == 400
    # no file refuses these: the methods are the ones that the files at each URL are named for
    assert _status_and_allow(client.post("/API/users/1")) == (405, "GET, HEAD")
    assert _status_and_allow(client.delete("/API/users/1")) == (405, "GET, HEAD")
    assert _status_and_allow(client.put("/API/users")) == (405, "GET, HEAD, POST")


def test_nested_resources_from_the_guide(tmp_path, caplog):
    users = {"1": {"id": "1", "name": "Ada"}, "2": {"id": "2", "name": "Grace"}}
    posts = {"7": {"id": "7", "user": "1"}}
    files = JSON_API_FROM_THE_GUIDE | NESTED_RESOURCES_FROM_THE_GUIDE
    client = _site_of(tmp_path, caplog, files, extras={"users": users, "posts": posts})

    assert client.get("/API/users/1/posts/7").get_json() == {"id": "7", "user": "1"}
    # the post exists, but it is not a post of user 2
    assert client.get("/API/users/2/posts/7").status_code == 404
    # the hook for the user answers for every path beneath it, and before the page for the user does
    assert client.get("/API/users/3/posts/7").status_code == 404
    assert client.delete("/API/users/3").status_code == 404
    assert client.delete("/API/users/1").status_code == 405


ME_PAGE = 'def main():\n    return "me"\n'


def test_listing_of_a_directory_is_read_again_when_its_modification_time_changes(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users/{user_id}.page.get.py": SHOW_USER})
    users = tmp_path / "site" / "users"
    a_minute_ago = time.time_ns() - 60 * 10**9
    os.utime(users, ns=(a_minute_ago, a_minute_ago))
    assert client.get("/users/me").text == "user me"

    # The time of the directory is put back after the file is added, which nothing does by itself. The
    # answer shows that the directory was not read again: it is the time that says whether to.
    (users / "me.page.get.py").write_text(ME_PAGE)
    os.utime(users, ns=(a_minute_ago, a_minute_ago))
    assert client.get("/users/me").text == "user me"

    # a second later, because some filesystems store a time that is set in whole seconds
    os.utime(users, ns=(a_minute_ago + 10**9, a_minute_ago + 10**9))
    assert client.get("/users/me").text == "me"


def test_page_and_static_file_are_found_in_the_listing_like_any_other_name(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users.tree.get.py": FILE_SERVER, "site/users/list.page.get.py": HOME_PAGE})
    users = tmp_path / "site" / "users"
    a_minute_ago = time.time_ns() - 60 * 10**9
    os.utime(users, ns=(a_minute_ago, a_minute_ago))
    assert [client.get(url).status_code for url in ("/users/me", "/users/logo.txt")] == [404, 404]

    # the time is put back as in the test above, and the answers show that the listing is all that is asked
    (users / "me.page.get.py").write_text(ME_PAGE)
    (users / "logo.txt").write_text("logo")
    os.utime(users, ns=(a_minute_ago, a_minute_ago))
    assert [client.get(url).status_code for url in ("/users/me", "/users/logo.txt")] == [404, 404]

    os.utime(users, ns=(a_minute_ago + 10**9, a_minute_ago + 10**9))
    assert [client.get(url).text for url in ("/users/me", "/users/logo.txt")] == ["me", "logo"]


def test_file_added_to_a_directory_that_was_read_long_ago_is_found(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users/{user_id}.page.get.py": SHOW_USER})
    users = tmp_path / "site" / "users"
    a_minute_ago = time.time_ns() - 60 * 10**9
    os.utime(users, ns=(a_minute_ago, a_minute_ago))
    assert client.get("/users/me").text == "user me"

    # the filesystem changes the time of the directory when the file is added, with no help from here
    (users / "me.page.get.py").write_text(ME_PAGE)
    assert client.get("/users/me").text == "me"


def test_listing_of_a_directory_that_changed_a_moment_ago_is_not_relied_on(tmp_path, caplog):
    client = _site_of(tmp_path, caplog, {"site/users/{user_id}.page.get.py": SHOW_USER})
    users = tmp_path / "site" / "users"
    now = time.time_ns()
    os.utime(users, ns=(now, now))
    assert client.get("/users/me").text == "user me"

    # where times are kept in whole seconds, a file added in the same second leaves the time as it was
    (users / "me.page.get.py").write_text(ME_PAGE)
    os.utime(users, ns=(now, now))
    assert client.get("/users/me").text == "me"


def test_name_in_another_letter_case_is_a_value_for_a_placeholder(tmp_path, caplog):
    client = _site_with_names_in_mixed_case(tmp_path, caplog)
    (tmp_path / "site" / "Admin" / "{Year}.page.get.py").write_text('def main(Year):\n    return "year " + Year\n')

    assert client.get("/Admin/1999").text == "year 1999"
    assert client.get("/Admin/Report").text == "report"
    # a name in another letter case is not the name of Report.page.get.py, so it is a value
    assert client.get("/Admin/report").text == "year report"

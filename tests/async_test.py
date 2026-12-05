"""Tests of async code in a webapp, under either app, and of the app of get_asgi_app() as an ASGI server calls it.

The rest of the suite runs against both apps too: see the protocol fixture in conftest.py.
"""

import asyncio
import concurrent.futures
import contextvars
import gc
import itertools
import sys
import threading
import warnings
from types import SimpleNamespace

import pytest

import cylinder


def _app(tmp_path, caplog, files, app_map=None):
    """Return the app of cylinder.get_app() for a site made of files, as {path below tmp_path: source}.

    The protocol fixture puts get_asgi_app() in the place of get_app() for the tests that ask for it.
    """
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return cylinder.get_app(app_map or (lambda: (tmp_path, "site")), log_handler=caplog.handler)


def _scope(path="/", **fields):
    """Return the scope of a GET request for path, as an ASGI server passes it, with fields in place of its own."""
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "query_string": b"",
        "headers": [(b"host", b"example.com")],
        **fields,
    }


async def _serve(app, scope, parts=(b"",), received=None):
    """Answer a request with an ASGI app as a server does, and return (status, headers, body) of the response.

    The body of the request arrives in parts, and the client is gone once all have been received. received, if
    given, is a list that each part is appended to when the app receives it.
    """
    messages = [{"type": "http.request", "body": part, "more_body": n < len(parts)} for n, part in enumerate(parts, 1)]
    sent = []

    async def receive():
        if not messages:
            return {"type": "http.disconnect"}
        message = messages.pop(0)
        if received is not None:
            received.append(message["body"])
        return message

    async def send(message):
        sent.append(message)

    await app(scope, receive, send)
    start, *body = sent
    assert [message["type"] for message in sent] == ["http.response.start"] + ["http.response.body"] * len(body)
    assert [message["more_body"] for message in body] == [True] * (len(body) - 1) + [False]
    return start["status"], start["headers"], b"".join(message["body"] for message in body)


def _asgi_app(tmp_path, caplog, files):
    """Return the app of get_asgi_app() for a site made of files, to call as an ASGI server does."""
    for name, source in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return cylinder.get_asgi_app(lambda: (tmp_path, "site"), log_handler=caplog.handler)


def _run_and_leave_tasks(coroutine):
    """Return what a coroutine returns, from an event loop of its own that is closed with its tasks as they are.

    Not asyncio.run(), which waits for every task when it ends, and so for ever for one that is never woken again.
    """
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coroutine)
    finally:
        loop.close()


def _ran(name):
    """Return the source of an async hook that appends its name to the Ran header."""
    return f'async def main(response):\n    await asyncio.sleep(0)\n    response.headers.add("Ran", "{name}")\n    return response\n'


ASYNC_SITE = {
    "site.hook.early.py": "import asyncio\n" + _ran("early"),
    "site.hook.late.py": "import asyncio\n" + _ran("late"),
    "site.page.get.py": 'import asyncio\n\nasync def main(response, greeting):\n    await asyncio.sleep(0)\n    return greeting\n',
    "site.404.py": 'async def main(e):\n    return f"no page: {e.code}"\n',
    "site/failing.page.get.py": 'async def main():\n    raise RuntimeError("the query failed")\n',
    "site.500.py": 'async def main(e):\n    return f"sorry: {e.original_exception}"\n',
}


@pytest.mark.usefixtures("protocol")
def test_app_map_hooks_pages_and_error_handlers_can_each_be_async(tmp_path, caplog):
    async def app_map():
        await asyncio.sleep(0)
        return tmp_path, "site", {"greeting": "hello"}

    client = _app(tmp_path, caplog, ASYNC_SITE, app_map).test_client()

    page, missing, failing = client.get("/"), client.get("/missing"), client.get("/failing")

    assert (page.status_code, page.text, page.headers.getlist("Ran")) == (200, "hello", ["early", "late"])
    assert (missing.status_code, missing.text, missing.headers.getlist("Ran")) == (404, "no page: 404", ["early", "late"])
    assert (failing.status_code, failing.text) == (500, "sorry: the query failed")
    assert "RuntimeError: the query failed" in caplog.text


def test_coroutines_of_a_request_run_in_one_event_loop(tmp_path, caplog, protocol):
    loops = []

    async def app_map():
        loops.append(asyncio.get_running_loop())
        return tmp_path, "site", {"loops": loops}

    page = "import asyncio\n\nasync def main(loops):\n    return str(asyncio.get_running_loop() is loops[0])\n"
    client = _app(tmp_path, caplog, {"site.page.get.py": page}, app_map).test_client()

    # so something made in app_map(), such as a connection from an async pool, can be used by the page
    assert client.get("/").text == "True"
    # Under WSGI the loop is the request's own, and is closed once it has been answered. Under ASGI it is the
    # server's, and the test client runs one for each request.
    assert loops[0].is_closed()


@pytest.mark.parametrize("kinds", list(itertools.product(["def", "async def"], repeat=4)), ids=lambda kinds: "-".join(kind.split()[0] for kind in kinds))
@pytest.mark.usefixtures("protocol")
def test_context_variable_that_one_file_sets_is_seen_by_the_files_after_it(tmp_path, caplog, kinds):
    # as where a request runs in one thread, though under WSGI a coroutine runs in a context of its own, and
    # under ASGI a sync function does, on a worker thread
    map_kind, *file_kinds = kinds
    var = contextvars.ContextVar("trail")

    def sync_map():
        var.set("map")
        return tmp_path, "site", {"var": var}

    async def async_map():
        return sync_map()

    source = "{} main(var):\n    var.set(var.get() + ',{}')\n    return var.get()\n"
    names = ["hook.early", "page.get", "hook.late"]
    files = {f"site.{name}.py": source.format(kind, name) for kind, name in zip(file_kinds, names)}
    client = _app(tmp_path, caplog, files, sync_map if map_kind == "def" else async_map).test_client()

    assert client.get("/").text == "map,hook.early,page.get,hook.late"


@pytest.mark.parametrize("kind", ["def", "async def"])
@pytest.mark.usefixtures("protocol")
def test_context_variable_that_a_file_sets_before_it_fails_is_seen_by_the_error_handler(tmp_path, caplog, kind):
    var = contextvars.ContextVar("user")
    files = {
        "site.hook.early.py": f"{kind} main(var, abort):\n    var.set('ada')\n    abort(401)\n",
        "site.401.py": "def main(var):\n    return f'not for {var.get()}'\n",
    }
    client = _app(tmp_path, caplog, files, lambda: (tmp_path, "site", {"var": var})).test_client()

    assert client.get("/").text == "not for ada"


@pytest.mark.parametrize("kinds", list(itertools.product(["def", "async def"], repeat=2)), ids=lambda kinds: "-".join(kind.split()[0] for kind in kinds))
def test_token_that_one_file_gets_from_a_context_variable_resets_it_in_a_later_one(tmp_path, caplog, protocol, kinds):
    # As OpenTelemetry's detach() does in a late hook, for what attach() bound in an early one. Under ASGI all of a
    # request runs in one context. Under WSGI a coroutine runs in a copy, and a token is good only in the context
    # that it came from.
    early, late = kinds
    var, tokens = contextvars.ContextVar("span", default="none"), []
    files = {
        "site.hook.early.py": f"{early} main(var, tokens, response):\n    tokens.append(var.set('span'))\n    return response\n",
        "site.page.get.py": "def main(var):\n    return var.get()\n",
        # reset() returns None: the late hook is one line, which runs where the reset fails as well
        "site.hook.late.py": f"{late} main(var, tokens, response):\n    return var.reset(tokens.pop()) or response\n",
    }
    client = _app(tmp_path, caplog, files, lambda: (tmp_path, "site", {"var": var, "tokens": tokens})).test_client()

    response = client.get("/")

    if protocol == "asgi" or kinds == ("def", "def"):
        assert (response.status_code, response.text) == (200, "span")
    else:
        assert response.status_code == 500
        assert "was created in a different Context" in caplog.text


@pytest.mark.parametrize("kind", ["def", "async def"])
@pytest.mark.usefixtures("protocol")
def test_cylinders_own_log_lines_carry_what_a_hook_binds_for_logging(tmp_path, caplog, kind):
    var = contextvars.ContextVar("user", default="nobody")

    def add_user(record):
        record.user = var.get()
        return True

    caplog.handler.addFilter(add_user)
    files = {
        "site.hook.early.py": f"{kind} main(var, response):\n    var.set('ada')\n    return response\n",
        "site.page.get.py": "def main():\n    return 'hello'\n",
    }
    client = _app(tmp_path, caplog, files, lambda: (tmp_path, "site", {"var": var})).test_client()

    assert client.get("/").text == "hello"
    assert [record.user for record in caplog.records if "request completed" in record.getMessage()] == ["ada"]


FORM_AND_JSON_PAGES = {
    "site.page.post.py": 'async def main(request):\n    return request.form["name"]\n',
    "site/api.page.post.py": 'async def main(request):\n    return request.get_json()["name"]\n',
}


@pytest.mark.usefixtures("protocol")
def test_async_page_reads_the_body_as_a_sync_one_does(tmp_path, caplog):
    client = _app(tmp_path, caplog, FORM_AND_JSON_PAGES).test_client()

    assert client.post("/", data={"name": "Ada"}).text == "Ada"
    assert client.post("/api", json={"name": "Grace"}).text == "Grace"


HOOK_THAT_READS_THE_BODY = "async def main(request):\n    request.shallow = False\n    return request.get_data()\n"


@pytest.mark.parametrize("reader", ["app_map", "hook"])
def test_async_app_map_or_hook_reads_the_body_under_wsgi_only(tmp_path, caplog, protocol, reader):
    async def app_map(request):
        request.shallow = False
        request.get_data()
        return tmp_path, "site"

    files = {"site.page.post.py": "def main(request):\n    return request.data\n"}
    if reader == "hook":
        files["site.hook.early.py"] = HOOK_THAT_READS_THE_BODY
    client = _app(tmp_path, caplog, files, app_map if reader == "app_map" else None).test_client()

    response = client.post("/", data=b"the body")

    # Under ASGI async code runs on the event loop, which cannot wait for the body to arrive. The log says why.
    if protocol == "wsgi":
        assert (response.status_code, response.text) == (200, "the body")
    else:
        assert response.status_code == 500
        assert "app_map(), a hook or an error handler that reads it must be sync" in caplog.text


def test_wsgi_app_leaves_the_event_loop_of_the_servers_thread_as_it_was(tmp_path, caplog):
    # The runner of a request makes a loop of its own. Had it set that one as the thread's, it would have unset it
    # once the request was answered, and taken away the loop that the server or a test had set there.
    client = _app(tmp_path, caplog, {"site.page.get.py": "async def main():\n    return 'hello'\n"}).test_client()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        assert client.get("/").text == "hello"
        assert asyncio.get_event_loop() is loop
    finally:
        asyncio.set_event_loop(None)
        loop.close()


def test_wsgi_app_inside_a_running_event_loop_answers_an_async_page_with_a_500_and_closes_it(tmp_path, caplog, monkeypatch):
    # As where an async def test calls the test client: the request's own event loop cannot run inside another, so
    # the page never runs. Its coroutine was dropped, and Python warned that it was never awaited.
    async def main():
        # here, and not in the handler file, where a line that never runs fails the coverage of the suite
        return "home"

    monkeypatch.setitem(sys.modules, "the_test", SimpleNamespace(main=main))
    client = _app(tmp_path, caplog, {"site.page.get.py": "from the_test import main\n"}).test_client()

    async def get():
        return client.get("/").status_code

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert asyncio.run(get()) == 500
        gc.collect()
    assert [str(warning.message) for warning in caught] == []
    assert "cannot be called from a running event loop" in caplog.text


@pytest.mark.usefixtures("protocol")
def test_body_can_be_read_a_line_at_a_time_as_a_file(tmp_path, caplog):
    page = "import io\n\ndef main(request):\n    return io.BufferedReader(request.stream).readline()\n"
    client = _app(tmp_path, caplog, {"site.page.post.py": page}).test_client()

    assert client.post("/", data=b"first line\nsecond line\n").text == "first line\n"


@pytest.mark.usefixtures("protocol")
def test_test_client_gives_either_app_the_address_that_a_test_sets(tmp_path, caplog):
    client = _app(tmp_path, caplog, {"site.page.get.py": "def main(request):\n    return str(request.remote_addr)\n"}).test_client()

    assert client.get("/", environ_base={"REMOTE_ADDR": "203.0.113.9"}).text == "203.0.113.9"
    assert client.get("/").text == "None"


def test_asgi_app_answers_the_lifespan_protocol_with_nothing_to_do(caplog):
    app = cylinder.get_asgi_app(lambda: ("test_sites", "minimum_site"), log_handler=caplog.handler)
    messages, log = [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}], []

    async def receive():
        log.append(messages[0]["type"])
        return messages.pop(0)

    async def send(message):
        log.append(message["type"])

    asyncio.run(app({"type": "lifespan", "asgi": {"version": "3.0"}}, receive, send))

    # the server is told that the app has started before it says that it stops
    assert log == ["lifespan.startup", "lifespan.startup.complete", "lifespan.shutdown", "lifespan.shutdown.complete"]


def test_asgi_app_refuses_a_websocket_without_raising(caplog):
    # A server answers a WebSocket that is closed before it is accepted with a 403. Raised, the error was logged
    # with a traceback by the server, for a request that any client can send.
    app = cylinder.get_asgi_app(lambda: ("test_sites", "minimum_site"), log_handler=caplog.handler)
    sent = []

    async def send(message):
        sent.append(message)

    asyncio.run(app({"type": "websocket", "asgi": {"version": "3.0"}, "path": "/"}, None, send))

    assert sent == [{"type": "websocket.close"}]


def test_asgi_app_raises_for_a_kind_of_connection_that_it_does_not_know(caplog):
    app = cylinder.get_asgi_app(lambda: ("test_sites", "minimum_site"), log_handler=caplog.handler)

    with pytest.raises(ValueError, match="Cylinder answers HTTP requests, and not 'webtransport'"):
        asyncio.run(app({"type": "webtransport"}, None, None))


def test_asgi_app_sends_the_status_as_a_number_and_headers_as_asgi_has_them(tmp_path, caplog):
    # The names in lowercase, and the values without the spaces and tabs around them, which HTTP reads as no part of
    # a value: h11, which Hypercorn uses, refuses a value that has them, and the response was never sent.
    page = 'def main(response):\n    response.headers["X-Answer"] = " 42\\t"\n    return "home"\n'
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page})

    status, headers, body = asyncio.run(_serve(app, _scope()))

    assert (status, body) == (200, b"home")
    assert (b"x-answer", b"42") in headers


def test_sync_page_reads_the_body_as_it_arrives(tmp_path, caplog):
    # a read gives what has arrived, up to the size asked for, and waits only when nothing has
    page = "def main(request):\n    first = request.stream.read(1)\n    return first + b'|' + request.stream.read()\n"
    app = _asgi_app(tmp_path, caplog, {"site.page.post.py": page})
    received = []

    status, _, body = asyncio.run(_serve(app, _scope(method="POST"), [b"ab", b"", b"cdef"], received))

    assert (status, body) == (200, b"a|bcdef")
    assert received == [b"ab", b"", b"cdef"]


def test_body_of_a_request_that_an_early_hook_turns_away_is_never_received(tmp_path, caplog):
    files = {"site.hook.early.py": "def main(abort):\n    abort(401)\n", "site.page.post.py": "def main(request):\n    return request.data\n"}
    app = _asgi_app(tmp_path, caplog, files)
    received = []

    status, _, _ = asyncio.run(_serve(app, _scope(method="POST"), [b"a large upload"], received))

    assert (status, received) == (401, [])


@pytest.mark.parametrize("page", [
    "def main(request):\n    return request.get_data()\n",
    "async def main(request):\n    return request.get_data()\n",
], ids=["sync", "async"])
def test_request_whose_client_leaves_before_its_body_has_arrived_is_a_400(tmp_path, caplog, page):
    app = _asgi_app(tmp_path, caplog, {"site.page.post.py": page})

    # the first client stays until the body has arrived, and the second is gone before any of it does
    assert asyncio.run(_serve(app, _scope(method="POST"), [b"the body"]))[::2] == (200, b"the body")
    status, _, _ = asyncio.run(_serve(app, _scope(method="POST"), parts=()))

    # an async page then never runs, and is not reported as never awaited, which would fail this test
    assert status == 400


HOOK_THAT_LIMITS_THE_BODY = "def main(request, response):\n    request.max_content_length = 5\n    return response\n"


@pytest.mark.parametrize("kind", ["def", "async def"])
@pytest.mark.usefixtures("protocol")
def test_body_longer_than_the_max_content_length_that_a_hook_sets_is_a_413(tmp_path, caplog, kind):
    files = {"site.hook.early.py": HOOK_THAT_LIMITS_THE_BODY, "site.page.post.py": f"{kind} main(request):\n    return request.get_data()\n"}
    client = _app(tmp_path, caplog, files).test_client()

    assert (client.post("/", data=b"12345").text, client.post("/", data=b"123456").status_code) == ("12345", 413)


def test_body_of_an_async_page_is_received_only_up_to_the_max_content_length(tmp_path, caplog):
    # It is held in memory, and was received in full before Werkzeug refused it. Sent without a Content-Length, it is
    # refused once it has grown past the limit.
    files = {"site.hook.early.py": HOOK_THAT_LIMITS_THE_BODY, "site.page.post.py": "async def main(request):\n    return request.get_data()\n"}
    app = _asgi_app(tmp_path, caplog, files)
    received = []

    assert asyncio.run(_serve(app, _scope(method="POST"), [b"123", b"45"]))[::2] == (200, b"12345")
    status, _, _ = asyncio.run(_serve(app, _scope(method="POST"), [b"123", b"456", b"789"], received))

    assert (status, received) == (413, [b"123", b"456"])


def test_body_of_an_async_page_is_received_only_up_to_16_mib_unless_a_hook_sets_another_limit(tmp_path, caplog):
    # A body of any size was held in memory, also one sent with a GET to an async page that never reads it, and a
    # client could fill the memory. A hook that sets request.max_content_length sets a limit higher or lower.
    files = {
        "site.hook.early.py": "def main(request, response):\n    if request.args:\n        request.max_content_length = 17 * 2**20\n    return response\n",
        "site.page.post.py": "async def main(request):\n    return str(len(request.get_data()))\n",
    }
    app = _asgi_app(tmp_path, caplog, files)
    mib, received = b"x" * 2**20, []

    assert asyncio.run(_serve(app, _scope(method="POST"), [mib] * 16))[::2] == (200, b"16777216")
    status, _, _ = asyncio.run(_serve(app, _scope(method="POST"), [mib] * 16 + [b"x", mib], received))
    raised = asyncio.run(_serve(app, _scope(method="POST", query_string=b"raised"), [mib] * 16 + [b"x"]))

    assert (status, len(received)) == (413, 17)
    assert raised[::2] == (200, b"16777217")


@pytest.mark.parametrize(("files", "limit"), [
    ({}, 16 * 2**20),
    ({"site.hook.early.py": HOOK_THAT_LIMITS_THE_BODY}, 5),
], ids=["16 MiB", "max_content_length"])
def test_body_of_an_async_page_whose_content_length_is_past_the_limit_is_refused_before_any_of_it_is_received(tmp_path, caplog, files, limit):
    # As Werkzeug refuses it for a sync page, from the header alone. It was received up to the limit first, and a
    # client that waits for the server to say "100 Continue", which it does at the first receive(), sent all of that.
    page = {"site.page.post.py": "async def main(request):\n    return str(len(request.get_data()))\n"}
    app = _asgi_app(tmp_path, caplog, files | page)

    def post(content_length, received=None):
        headers = [(b"host", b"example.com"), (b"content-length", str(content_length).encode())]
        return asyncio.run(_serve(app, _scope(method="POST", headers=headers), [b"12345"], received))

    received = []
    status, _, _ = post(limit + 1, received)

    assert (status, received) == (413, [])
    assert post(5)[::2] == (200, b"5")


PAGE_THAT_TELLS_WHAT_IT_SAW = """def main(request):
    return "|".join([
        str(request.remote_addr), request.host, request.root_path, request.path, request.headers["Accept"],
        request.cookies["a"] + request.cookies["b"],
    ])
"""


@pytest.mark.parametrize("path", ["/app/page", "/page"], ids=["root path in the path", "root path left out"])
def test_asgi_scope_is_read_as_a_wsgi_server_reads_a_request(tmp_path, caplog, path):
    app = _asgi_app(tmp_path, caplog, {"site/page.page.get.py": PAGE_THAT_TELLS_WHAT_IT_SAW})
    headers = [(b"host", b"example.com"), (b"accept", b"text/html"), (b"accept", b"*/*"), (b"cookie", b"a=1"), (b"cookie", b"b=2")]
    scope = _scope(path, root_path="/app", headers=headers, client=("203.0.113.9", 4321), server=None)

    status, _, body = asyncio.run(_serve(app, scope))

    # a header that comes twice is one value, and cookies that come in two headers are both read
    assert (status, body) == (200, b"203.0.113.9|example.com|/app|/page|text/html,*/*|12")


PAGE_THAT_CHECKS_ITS_ENVIRONMENT = """import wsgiref.validate

def main(request):
    wsgiref.validate.check_environ(request.environ)
    return request.environ["SERVER_NAME"] + ":" + request.environ["SERVER_PORT"]
"""


@pytest.mark.parametrize(("server", "scheme", "expected"), [
    (("example.com", 8080), "http", b"example.com:8080"),
    (("/run/site.sock", None), "https", b"/run/site.sock:443"),
    (None, "http", b"localhost:80"),
], ids=["address", "unix socket", "none"])
def test_environment_has_every_key_that_pep_3333_asks_a_wsgi_server_for(tmp_path, caplog, server, scheme, expected):
    # Code that read one, or handed the environment to another WSGI app, failed under ASGI only. ASGI can give no
    # server, or one without a port, as for a unix socket.
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": PAGE_THAT_CHECKS_ITS_ENVIRONMENT})

    status, _, body = asyncio.run(_serve(app, _scope(server=server, scheme=scheme)))

    assert (status, body) == (200, expected)


def _serve_two_at_once(app):
    async def both():
        return await asyncio.wait_for(asyncio.gather(_serve(app, _scope()), _serve(app, _scope())), timeout=10)

    return [body for _, _, body in asyncio.run(both())]


def test_sync_pages_of_two_requests_run_at_once_on_worker_threads(tmp_path, caplog, monkeypatch):
    # each page waits for the other: on the event loop, the first would wait there for ever
    monkeypatch.setitem(sys.modules, "the_other_request", SimpleNamespace(barrier=threading.Barrier(2, timeout=10)))
    page = "import the_other_request\n\ndef main():\n    the_other_request.barrier.wait()\n    return 'done'\n"
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page})

    assert _serve_two_at_once(app) == [b"done", b"done"]


class _ThreadForEachCall(concurrent.futures.ThreadPoolExecutor):
    """A pool that starts a thread for each call, as a pool that the requests share may give a call any of its own."""

    def submit(self, fn, /, *args, **kwargs):
        future = concurrent.futures.Future()
        threading.Thread(target=lambda: future.set_result(fn(*args, **kwargs))).start()
        return future


PAGE_THAT_SAYS_WHERE_IT_RUNS = """import threading
import the_other_request

def main(response, ran_on):
    ran_on.append(threading.current_thread())
    the_other_request.barrier.wait()
    response.call_on_close(lambda: ran_on.append(threading.current_thread()))

    def body():
        ran_on.append(threading.current_thread())
        yield "done"

    response.response = body()
    return response
"""


def test_plain_code_of_a_request_runs_on_one_thread_of_its_own(tmp_path, caplog, monkeypatch):
    # A sqlite3 connection that app_map() opened worked on that thread only. The page used it on another, and the
    # cleanup closed it on a third, where the requests shared the event loop's pool. Here that pool gives each call a
    # thread of its own, and the pages of two requests wait for each other, so that both are answered at once.
    monkeypatch.setitem(sys.modules, "the_other_request", SimpleNamespace(barrier=threading.Barrier(2, timeout=10)))
    (tmp_path / "site.page.get.py").write_text(PAGE_THAT_SAYS_WHERE_IT_RUNS)
    requests = []

    def app_map():
        requests.append([threading.current_thread()])
        return tmp_path, "site", {"ran_on": requests[-1]}

    app = cylinder.get_asgi_app(app_map, log_handler=caplog.handler)

    async def serve():
        sent = []

        async def receive():
            # the page reads no body, and the client stays until it has all of the response
            await asyncio.Future()

        async def send(message):
            sent.append(message.get("body") or b"")

        await app(_scope(), receive, send)
        return b"".join(sent)

    async def both():
        asyncio.get_running_loop().set_default_executor(_ThreadForEachCall())
        return await asyncio.wait_for(asyncio.gather(serve(), serve()), timeout=10)

    assert asyncio.run(both()) == [b"done", b"done"]
    # app_map(), main(), the streamed body and the cleanup, each request on a thread of its own, and not the loop's
    assert [len(ran_on) for ran_on in requests] == [4, 4]
    threads = [set(ran_on) for ran_on in requests]
    assert [len(ran_on) for ran_on in threads] == [1, 1]
    assert len(threads[0] | threads[1] | {threading.current_thread()}) == 3


def test_async_pages_of_two_requests_run_at_once_on_the_event_loop(tmp_path, caplog, monkeypatch):
    monkeypatch.setitem(sys.modules, "the_other_request", SimpleNamespace(barrier=asyncio.Barrier(2)))
    page = "import the_other_request\n\nasync def main():\n    await the_other_request.barrier.wait()\n    return 'done'\n"
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page})

    assert _serve_two_at_once(app) == [b"done", b"done"]


STREAMING_PAGE = """import threading

def main(request, response, events):
    def body():
        events.append(("chunk made on", threading.get_ident()))
        yield "first "
        if request.args.get("fail"):
            raise RuntimeError("the stream broke")
        yield "second"
    response.call_on_close(lambda: events.append(("closed", None)))
    response.response = body()
    return response
"""


def test_streamed_body_is_made_on_a_worker_thread_and_closed_once_it_has_been_sent(tmp_path, caplog):
    (tmp_path / "site.page.get.py").write_text(STREAMING_PAGE)
    events = []
    app = cylinder.get_asgi_app(lambda: (tmp_path, "site", {"events": events}), log_handler=caplog.handler)

    async def receive():
        # the page reads no body, and the client stays until it has all of the response
        await asyncio.Future()

    async def send(message):
        events.append(("sent", message.get("body")))

    async def serve(query_string):
        events.clear()
        await app(_scope(query_string=query_string), receive, send)

    def sent_and_made_on_another_thread():
        made_on = {thread for event, thread in events if event == "chunk made on"}
        return [body for event, body in events if event == "sent"], made_on and threading.get_ident() not in made_on

    asyncio.run(serve(b""))
    assert sent_and_made_on_another_thread() == ([None, b"first ", b"second", b""], True)
    assert events[-1] == ("closed", None)

    # the server is told, as a WSGI server is when the body that it iterates raises
    with pytest.raises(RuntimeError, match="the stream broke"):
        asyncio.run(serve(b"fail=yes"))
    assert sent_and_made_on_another_thread() == ([None, b"first "], True)
    assert events[-1] == ("closed", None)


async def _serve_counting_turns(app, scope):
    """Answer a GET or a HEAD as an ASGI server does, and return [(turns, message)] for what the app sent.

    turns is how many times the event loop had run another task before the message was sent.
    """
    turns, sent = 0, []
    request = [{"type": "http.request", "body": b"", "more_body": False}]

    async def take_turns():
        nonlocal turns
        while True:
            await asyncio.sleep(0)
            turns += 1

    async def receive():
        # the client stays until it has all of the response
        return request.pop() if request else await asyncio.Future()

    async def send(message):
        sent.append((turns, message))

    other_task = asyncio.create_task(take_turns())
    await app(scope, receive, send)
    other_task.cancel()
    return sent


@pytest.mark.parametrize(("method", "header", "status", "length"), [
    ("GET", None, 200, 102400),
    ("GET", (b"range", b"bytes=100-199"), 206, 100),
    ("GET", (b"if-modified-since", b"Fri, 01 Jan 2100 00:00:00 GMT"), 304, 0),
    ("HEAD", None, 200, 0),
], ids=["whole", "range", "not modified", "HEAD"])
def test_body_ends_as_soon_as_the_client_has_all_of_it(tmp_path, caplog, method, header, status, length):
    # A client can close the connection once it has what it was told to expect: as much as the Content-Length
    # says, or no body at all. Hypercorn logged a request twice where the client did that before the end of
    # the body was sent. Sent before the event loop runs anything else, the end is never too late.
    app = _asgi_app(tmp_path, caplog, {"site.tree.get.py": "from cylinder import static_file as main\n"})
    (tmp_path / "site").mkdir()
    # read in several chunks
    (tmp_path / "site" / "file.bin").write_bytes(bytes(range(256)) * 400)
    headers = [(b"host", b"example.com"), *([header] if header else [])]

    sent = asyncio.run(_serve_counting_turns(app, _scope("/file.bin", method=method, headers=headers)))

    (_, start), *body = sent
    assert (start["status"], len(b"".join(message["body"] for _, message in body))) == (status, length)
    (turns_before_end, _), (turns_at_end, end) = sent[-2:]
    assert (end["more_body"], turns_at_end) == (False, turns_before_end)


def test_header_with_an_underscore_in_its_name_is_dropped_as_a_wsgi_server_drops_it(tmp_path, caplog):
    # A proxy that replaces the X-Real-Ip that a client sends leaves X_Real_Ip alone. In the WSGI environment
    # the two are one name, and the client's value was read as part of the proxy's.
    page = "def main(request):\n    return request.headers['X-Real-Ip'] + '|' + request.content_type\n"
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page})
    headers = [
        (b"host", b"example.com"), (b"x-real-ip", b"203.0.113.9"), (b"x_real_ip", b"6.6.6.6"),
        (b"content-type", b"text/plain"), (b"content_type", b"text/html"),
    ]

    status, _, body = asyncio.run(_serve(app, _scope(headers=headers)))

    assert (status, body) == (200, b"203.0.113.9|text/plain")


@pytest.mark.usefixtures("protocol")
def test_body_that_is_handed_on_as_it_was_set_can_be_any_iterable(tmp_path, caplog):
    # with direct_passthrough, Werkzeug gives the server the body as it was set: a list has no close()
    page = "def main(response):\n    response.response = [b'first ', b'second']\n    response.direct_passthrough = True\n    return response\n"
    client = _app(tmp_path, caplog, {"site.page.get.py": page}).test_client()

    assert client.get("/").data == b"first second"


@pytest.mark.usefixtures("protocol")
def test_none_among_the_chunks_of_a_streamed_body_is_an_error_in_the_server_and_not_its_end(tmp_path, caplog):
    # A WSGI server fails on it. Under ASGI it once ended the body, and the client was sent part of it with a 200.
    page = "def main(response):\n    def chunks():\n        yield b'first '\n        yield None\n    response.response = chunks()\n    return response\n"
    client = _app(tmp_path, caplog, {"site.page.get.py": page}).test_client()

    with pytest.raises(TypeError):
        # the test client of the WSGI app makes the body when it is read
        client.get("/").data


async def _async_chunks():
    yield b"never sent"


class _AsyncOnly:
    """A body that only async for can read, as a file that aiofiles opens is."""

    def __aiter__(self):
        return self


class _EitherWay:
    """A body that for and async for can each read, as the ByteStream of httpx is."""

    def __iter__(self):
        yield b"sent"

    def __aiter__(self):
        return self


PAGE_THAT_STREAMS_BODY = "async def main(response, body):\n    response.response = body()\n    return response\n"


@pytest.mark.parametrize("body, name", [(_async_chunks, "async_generator"), (_AsyncOnly, "_AsyncOnly")])
@pytest.mark.usefixtures("protocol")
def test_body_that_only_async_for_can_read_is_refused_by_the_file_that_sets_it(tmp_path, caplog, body, name):
    # where the 500 handler can answer: given to the server, it failed once the status had gone out
    files = {"site.page.get.py": PAGE_THAT_STREAMS_BODY, "site.500.py": "def main(e):\n    return f'sorry: {e.original_exception}'\n"}
    client = _app(tmp_path, caplog, files, lambda: (tmp_path, "site", {"body": body})).test_client()

    response = client.get("/")

    assert response.status_code == 500
    assert response.text == f"sorry: a streamed body is iterated with for, and not with async for; got {name}"


@pytest.mark.usefixtures("protocol")
def test_body_that_for_and_async_for_can_each_read_is_sent(tmp_path, caplog):
    files = {"site.page.get.py": PAGE_THAT_STREAMS_BODY}
    client = _app(tmp_path, caplog, files, lambda: (tmp_path, "site", {"body": _EitherWay})).test_client()

    assert client.get("/").data == b"sent"


PAGE_THAT_STREAMS_WHAT_IT_READS = """def main(request, response):
    def body():
        yield request.stream.read()
    response.response = body()
    return response
"""


def test_streamed_body_reads_the_request_body_under_wsgi_only(tmp_path, caplog, protocol):
    client = _app(tmp_path, caplog, {"site.page.post.py": PAGE_THAT_STREAMS_WHAT_IT_READS}).test_client()

    if protocol == "wsgi":
        assert client.post("/", data=b"the body").data == b"the body"
    else:
        # Once the response has started, what is left of the body is received only to learn when the client
        # leaves, and is not kept: kept, a large body sent to any streamed page would fill the memory.
        with pytest.raises(RuntimeError, match="once its response has started"):
            client.post("/", data=b"the body")


PAGE_THAT_COUNTS_WHAT_IT_MAKES = """def main(response, made, headers):
    def body():
        try:
            while True:
                made.append(len(made) + 1)
                yield b"abc"
        finally:
            made.append("closed")
    response.response = body()
    response.headers.update(headers)
    return response
"""


def _counting_app(tmp_path, caplog, length=None):
    """Return (app, made): the app of get_asgi_app() for a page that streams for ever, and what it has made."""
    (tmp_path / "site.page.get.py").write_text(PAGE_THAT_COUNTS_WHAT_IT_MAKES)
    made = []
    headers = {"Content-Length": length} if length else {}
    app_map = lambda: (tmp_path, "site", {"made": made, "headers": headers})  # noqa: E731
    return cylinder.get_asgi_app(app_map, log_handler=caplog.handler), made


async def _serve_stream(app, leave_after=None):
    """Answer a GET as an ASGI server does, and return the bodies of the messages that the app sent after the start.

    The client stays until the response has been sent, or leaves once it has been sent leave_after chunks. A
    server says that it has gone only once it has.
    """
    sent, left = [], asyncio.Event()
    request = [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        if request:
            return request.pop()
        await left.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if len(sent) - 1 == leave_after:
            left.set()

    await asyncio.wait_for(app(_scope(), receive, send), timeout=10)
    return [message["body"] for message in sent[1:]]


def test_no_more_of_a_body_is_made_or_sent_than_its_content_length_asks_for(tmp_path, caplog):
    # Chunks of three bytes reach a Content-Length of four in two, which go past it. The second is cut where the
    # body ends, as a WSGI server cuts it. Sent whole, Uvicorn raised from send() before writing any of it, and
    # the client was left with less of the body than it was told.
    app, made = _counting_app(tmp_path, caplog, length="4")

    assert asyncio.run(_serve_stream(app)) == [b"abc", b"a", b""]
    assert made == [1, 2, "closed"]


def test_body_in_memory_is_sent_only_up_to_a_content_length_that_a_page_sets(tmp_path, caplog):
    page = "def main(response):\n    response.data = b'hello world'\n    response.headers['Content-Length'] = '5'\n    return response\n"
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page})

    status, headers, body = asyncio.run(_serve(app, _scope()))

    assert (status, dict(headers)[b"content-length"], body) == (200, b"5", b"hello")


def test_streamed_body_stops_and_is_closed_when_the_client_leaves(tmp_path, caplog):
    # Uvicorn takes what is sent to a client that has gone without a word, and an endless stream was made for
    # ever. Only receive() says that the client has gone: the chunk that was being made then is the last.
    app, made = _counting_app(tmp_path, caplog)

    # no end is sent to a client that has gone
    assert asyncio.run(_serve_stream(app, leave_after=3)) == [b"abc"] * 4
    assert made == [1, 2, 3, 4, "closed"]


PAGE_THAT_WAITS_TO_MAKE_ITS_SECOND_CHUNK = """import the_test

def main(response, events):
    def body():
        yield b"first"
        the_test.release.wait(10)
        events.append("second made")
        yield b"second"
    response.call_on_close(lambda: events.append("cleaned up"))
    response.response = body()
    return response
"""


def test_app_that_the_server_cancels_while_a_chunk_is_made_ends_once_it_is_made_and_closes_the_body(tmp_path, caplog, monkeypatch):
    # As Uvicorn does at the end of --timeout-graceful-shutdown. The chunk is made in the request's context on a
    # worker thread, where the task that answers the request cannot enter it until the thread is done: woken at once
    # to be cancelled, that task was never woken again. And the body could not be closed while its generator ran, so
    # what call_on_close() registered never ran.
    release, events = threading.Event(), []
    monkeypatch.setitem(sys.modules, "the_test", SimpleNamespace(release=release))
    (tmp_path / "site.page.get.py").write_text(PAGE_THAT_WAITS_TO_MAKE_ITS_SECOND_CHUNK)
    app = cylinder.get_asgi_app(lambda: (tmp_path, "site", {"events": events}), log_handler=caplog.handler)

    async def serve():
        first_sent, sent = asyncio.Event(), []

        async def receive():
            # the client stays until it has all of the response
            await asyncio.Future()

        async def send(message):
            sent.append(message.get("body"))
            if message.get("body") == b"first":
                first_sent.set()

        task = asyncio.create_task(app(_scope(), receive, send))
        await asyncio.wait_for(first_sent.wait(), timeout=10)
        task.cancel()
        await asyncio.sleep(0.1)
        waited_for_the_chunk = not task.done()
        release.set()
        await asyncio.wait({task}, timeout=10)
        return waited_for_the_chunk, task.cancelled(), sent

    # nothing is sent once the app has been cancelled
    assert _run_and_leave_tasks(serve()) == (True, True, [None, b"first"])
    assert events == ["second made", "cleaned up"]


ASYNC_PAGE_WHOSE_FILE_WAITS_AT_THE_TOP = """import the_test

the_test.started.set()
the_test.release.wait(10)
main = the_test.main
"""


def test_async_page_that_the_server_cancels_while_its_file_runs_is_not_reported_as_never_awaited(tmp_path, caplog, monkeypatch):
    # As Uvicorn does at the end of --timeout-graceful-shutdown. The file runs on the request's thread, and a task that
    # is cancelled meanwhile is woken with the cancellation once the thread is done, and not with the coroutine of
    # main(). That was dropped, and Python warned that it was never awaited.
    started, release = threading.Event(), threading.Event()

    async def main():
        # here, and not in the handler file, where a line that never runs fails the coverage of the suite
        return "home"

    monkeypatch.setitem(sys.modules, "the_test", SimpleNamespace(started=started, release=release, main=main))
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": ASYNC_PAGE_WHOSE_FILE_WAITS_AT_THE_TOP})

    async def serve():
        task = asyncio.create_task(_serve(app, _scope()))
        await asyncio.to_thread(started.wait, 10)
        task.cancel()
        release.set()
        await asyncio.wait({task}, timeout=10)
        return task.cancelled()

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert asyncio.run(serve())
        gc.collect()
    assert [str(warning.message) for warning in caught] == []
    assert "| no response | request completed" in caplog.text


def test_app_that_is_cancelled_on_every_pass_of_the_event_loop_while_its_file_runs_is_given_one_callback(tmp_path, caplog, monkeypatch):
    # As a cancel scope of anyio does, which a timeout or a middleware of Starlette puts around an app: it cancels the
    # task again on every pass of the event loop, until the task has ended. That cannot be before the file has run on
    # the request's thread, and each cancellation added one more callback to the future that the task waits for:
    # hundreds of thousands for each second that the thread ran, all run by the event loop once it was done.
    started, release, closed = threading.Event(), threading.Event(), []

    async def main():
        return "home"

    monkeypatch.setitem(sys.modules, "the_test", SimpleNamespace(started=started, release=release, main=main))
    close = cylinder.close_returned_coroutine
    monkeypatch.setattr(cylinder, "close_returned_coroutine", lambda future: closed.append(close(future)))
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": ASYNC_PAGE_WHOSE_FILE_WAITS_AT_THE_TOP})

    async def serve():
        task = asyncio.create_task(_serve(app, _scope()))
        await asyncio.to_thread(started.wait, 10)
        for _ in range(3):
            task.cancel()
            await asyncio.sleep(0)
        release.set()
        await asyncio.wait({task}, timeout=10)
        return task.cancelled()

    assert asyncio.run(serve())
    # the coroutine of main() is closed by one callback, and not by one for each cancellation
    assert closed == [None]


async def _serve_and_cancel(app, waiting):
    """Answer a GET as an ASGI server does, and cancel the app once waiting is set. Return the types of the messages
    that it sent, once it has ended cancelled.

    A message that the app sends waits until it is cancelled, as one to a client that reads slowly can, and sets waiting.
    """
    sent, request = [], [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        return request.pop() if request else await asyncio.Future()

    async def send(message):
        sent.append(message["type"])
        waiting.set()
        await asyncio.Future()

    task = asyncio.create_task(app(_scope(), receive, send))
    await asyncio.wait_for(waiting.wait(), timeout=10)
    task.cancel()
    await asyncio.wait({task}, timeout=10)
    assert task.cancelled()
    return sent


ERROR_HANDLER_THAT_ABORTS_WITH_A_RESPONSE = """import werkzeug.wrappers

def main(abort, events):
    page = werkzeug.wrappers.Response("gone", 410)
    page.call_on_close(lambda: events.append("its cleanup"))
    abort(page)
"""


@pytest.mark.parametrize(("files", "sent", "cleaned_up"), [
    ({"site.page.get.py": "import asyncio\n\nasync def main(waiting):\n    waiting.set()\n    await asyncio.Future()\n"}, [], ["cleaned up"]),
    (
        {"site.page.get.py": "def main(abort):\n    abort(404)\n", "site.404.py": ERROR_HANDLER_THAT_ABORTS_WITH_A_RESPONSE},
        ["http.response.start"],
        ["its cleanup", "cleaned up"],
    ),
], ids=["while the page runs", "while the start of a response that an error handler made is sent"])
def test_request_that_the_server_cancels_before_it_has_been_answered_still_runs_its_cleanup(tmp_path, caplog, files, sent, cleaned_up):
    # As Uvicorn does at the end of --timeout-graceful-shutdown. No server is given a response then, which it would
    # close once it had sent it, and what call_on_close() registered never ran, on the response of app_map() nor on one
    # that a file made. The log said 200 for a response that was never sent.
    events, waiting = [], asyncio.Event()

    def app_map(response):
        response.call_on_close(lambda: events.append("cleaned up"))
        return tmp_path, "site", {"events": events, "waiting": waiting}

    for name, source in files.items():
        (tmp_path / name).write_text(source)
    app = cylinder.get_asgi_app(app_map, log_handler=caplog.handler)

    assert asyncio.run(_serve_and_cancel(app, waiting)) == sent
    assert events == cleaned_up
    assert "| no response | request completed" in caplog.text


class _ClientDisconnected(OSError):
    """What a server raises from send() once the client has gone, as the ASGI spec asks of it."""


@pytest.mark.parametrize(("failing", "sent", "made_after"), [
    ("http.response.start", ["http.response.start"], ["cleaned up"]),
    ("http.response.body", ["http.response.start", "http.response.body"], [1, "closed", "cleaned up"]),
], ids=["at the start", "in the body"])
def test_client_that_the_server_says_has_gone_from_send_gets_nothing_more_and_its_request_ends_without_an_error(tmp_path, caplog, failing, sent, made_after):
    # Raised to the server, the OSError was a traceback in its log, for a request that had been answered. At the start
    # of the response it was logged as a 500 as well, and what call_on_close() registered never ran.
    made = []

    def endless_body():
        # here, and not in the handler file, where a line that never runs fails the coverage of the suite
        try:
            while True:
                made.append(len(made) + 1)
                yield b"abc"
        finally:
            made.append("closed")

    (tmp_path / "site.page.get.py").write_text("def main(response, body):\n    response.response = body()\n    return response\n")

    def app_map(response):
        response.call_on_close(lambda: made.append("cleaned up"))
        return tmp_path, "site", {"body": endless_body}

    app = cylinder.get_asgi_app(app_map, log_handler=caplog.handler)
    attempts = []

    async def receive():
        # the client has gone, and the server has yet to say so here
        await asyncio.Future()

    async def send(message):
        attempts.append(message["type"])
        if message["type"] == failing:
            raise _ClientDisconnected("the client has gone")

    asyncio.run(asyncio.wait_for(app(_scope(), receive, send), timeout=10))

    # nothing more is sent to it, nor made for it, beside the chunk that it did not get
    assert (attempts, made) == (sent, made_after)
    assert [record.levelname for record in caplog.records if record.levelname != "DEBUG"] == ["INFO"]
    assert "| 200 OK | request completed" in caplog.text


class _ThreadThatCannotStart(concurrent.futures.ThreadPoolExecutor):
    """The thread of a request, where the system has no more threads to give: Python raises when it starts one."""

    def submit(self, fn, /, *args, **kwargs):
        raise RuntimeError("can't start new thread")


def test_request_whose_thread_cannot_start_ends_and_does_not_wait_for_ever(tmp_path, caplog, monkeypatch):
    # A task cannot be cancelled while code runs for it on its thread: see run_in_thread(). So it was never woken
    # where the code never ran, and the server could not end it, nor shut down.
    monkeypatch.setattr(cylinder, "ThreadPoolExecutor", _ThreadThatCannotStart)
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": "def main():\n    return 'home'\n"})

    async def serve():
        task = asyncio.create_task(_serve(app, _scope()))
        await asyncio.wait({task}, timeout=10)
        return task

    task = _run_and_leave_tasks(serve())
    assert task.done()
    with pytest.raises(RuntimeError, match="can't start new thread"):
        task.result()


def test_plain_code_that_lets_a_stop_iteration_out_is_a_500_and_does_not_wait_for_ever(tmp_path, caplog):
    # As next() does for a generator that finds nothing. A future cannot hold a StopIteration, and before Python 3.13
    # the one that asyncio makes for the work of a thread refused it, and was never done. So the request waited for
    # ever for code that had ended, and kept its thread, and the server could not end it, nor shut down.
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": "def main():\n    return next(iter([]))\n"})

    async def serve():
        task = asyncio.create_task(_serve(app, _scope()))
        await asyncio.wait({task}, timeout=10)
        return task

    task = _run_and_leave_tasks(serve())
    assert task.done()
    assert task.result()[0] == 500
    assert "StopIteration" in caplog.text
    # the app of get_app() answers it so too
    wsgi_app = cylinder.get_app(lambda: (tmp_path, "site"), log_handler=caplog.handler)
    assert wsgi_app.test_client().get("/").status_code == 500


AWAITS_A_TASK_THAT_IT_CANCELLED = """import asyncio

async def work():
    task = asyncio.create_task(asyncio.sleep(10))
    task.cancel()
    await task
"""


@pytest.mark.usefixtures("protocol")
@pytest.mark.parametrize("main", [
    "async def main():\n    await work()\n",
    "def main():\n    asyncio.run(work())\n",
], ids=["an async page", "a plain page that runs a coroutine"])
def test_cancelled_error_that_code_lets_out_is_a_500_where_nothing_cancelled_the_request(tmp_path, caplog, main):
    # As code does that awaits a task which it cancelled, or a future that a library cancelled when its connection
    # broke. A CancelledError is not an Exception, so nothing answered it: it went to the server, past the 500 handler
    # and the late hooks, and the log had no traceback. Uvicorn answered with a page of its own, and Werkzeug's
    # development server closed the connection without a word.
    app = _app(tmp_path, caplog, {
        "site.page.get.py": AWAITS_A_TASK_THAT_IT_CANCELLED + "\n" + main,
        "site.500.py": 'def main(e):\n    return f"sorry: {e.original_exception}"\n',
        "site.hook.late.py": 'def main(response):\n    response.headers["Ran"] = "late"\n    return response\n',
    })

    response = app.test_client().get("/")

    assert (response.status_code, response.headers.get("Ran")) == (500, "late")
    assert response.text.startswith("sorry: ") and "CancelledError" in response.text
    assert "asyncio.exceptions.CancelledError" in caplog.text


@pytest.mark.usefixtures("protocol")
@pytest.mark.parametrize(("page", "raised"), [
    ("def main():\n    return next(iter([]))\n", "StopIteration"),
    (AWAITS_A_TASK_THAT_IT_CANCELLED + "\nasync def main():\n    await work()\n", "CancelledError"),
], ids=["a StopIteration", "a CancelledError"])
def test_500_handler_finds_what_was_raised_as_the_cause_of_the_runtime_error_that_is_made_of_it(tmp_path, caplog, page, raised):
    # What the guide and the changelog say of e.original_exception. On 1.0.0 it was the StopIteration itself.
    handler = "def main(e):\n    error = e.original_exception\n    return f'{type(error).__name__} from {type(error.__cause__).__name__}'\n"
    app = _app(tmp_path, caplog, {"site.page.get.py": page, "site.500.py": handler})

    response = app.test_client().get("/")

    assert (response.status_code, response.text) == (500, f"RuntimeError from {raised}")


@pytest.mark.usefixtures("protocol")
def test_ctrl_c_while_an_async_page_waits_still_stops_the_program(tmp_path, caplog):
    # Python cancels the task that runs the page, and raises a KeyboardInterrupt once the task has ended cancelled.
    # That CancelledError is not one that the page let out: answered with a 500, the program ran on.
    page = "import asyncio\nimport signal\n\nasync def main():\n    signal.raise_signal(signal.SIGINT)\n    await asyncio.sleep(10)\n"
    app = _app(tmp_path, caplog, {"site.page.get.py": page})

    with pytest.raises(KeyboardInterrupt):
        app.test_client().get("/")

    assert "| no response | request completed" in caplog.text


STREAM_THAT_STOPS_THE_PROGRAM = """import sys

def main(response):
    def body():
        yield b"part"
        sys.exit(3)
    response.response = body()
    return response
"""


@pytest.mark.parametrize("page", [
    "import sys\n\ndef main():\n    sys.exit(3)\n",
    "import sys\n\nasync def main():\n    sys.exit(3)\n",
    STREAM_THAT_STOPS_THE_PROGRAM,
], ids=["a plain page", "an async page", "a streamed body"])
def test_sys_exit_in_a_request_reaches_the_server_and_leaves_its_event_loop_running(tmp_path, caplog, page):
    # A server such as Uvicorn catches what its app raises, logs it, and goes on. Raised in the task that answers the
    # request, a SystemExit went past the server: asyncio raised it out of the event loop, which stopped, and so did
    # the server, with every request in progress. Its log had a CancelledError, and nothing of the SystemExit.
    app = _asgi_app(tmp_path, caplog, {"site.page.get.py": page, "site/up.page.get.py": "def main():\n    return 'up'\n"})

    async def serve(path):
        request, sent = [{"type": "http.request", "body": b"", "more_body": False}], []

        async def receive():
            # the client stays until the response has been sent
            return request.pop() if request else await asyncio.Future()

        async def send(message):
            sent.append(message.get("body"))

        await app(_scope(path), receive, send)
        return sent

    async def server():
        with pytest.raises(SystemExit):
            await serve("/")
        return await serve("/up")

    assert asyncio.run(server()) == [None, b"up", b""]

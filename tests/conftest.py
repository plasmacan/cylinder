import asyncio
import logging
import sys
from types import SimpleNamespace

import pytest
import werkzeug.http
import werkzeug.test
import werkzeug.wsgi

import cylinder


@pytest.fixture(params=["wsgi", "asgi"])
def protocol(request, monkeypatch):
    """Run a test against the app of get_app(), and again against the app of get_asgi_app() in its place.

    The test client of either is werkzeug's, so a test reads the same for both.
    """
    if request.param == "asgi":
        monkeypatch.setattr(cylinder, "get_app", get_asgi_app_with_test_client)
    return request.param


def get_asgi_app_with_test_client(*args, **kwargs):
    """Return the app of cylinder.get_asgi_app(), with a test client as the app of get_app() has one."""
    app = cylinder.get_asgi_app(*args, **kwargs)
    app.test_client = lambda: werkzeug.test.Client(served_as_wsgi(app))
    return app


def served_as_wsgi(asgi_app):
    """Return a WSGI app that answers each request with an ASGI app, run to the end in an event loop of its own.

    Werkzeug's test client calls it as it calls a WSGI app. The whole response is sent before it returns, so
    what was registered with call_on_close() has run by then.
    """

    def wsgi_app(environ, start_response):
        stream = werkzeug.wsgi.get_input_stream(environ)
        chunks, is_started, has_ended = [], False, False

        async def receive():
            nonlocal has_ended
            # After the body, a server says that the client has gone, once it has. This client never goes.
            if has_ended:
                await asyncio.Future()
            body = stream.read(65536)
            has_ended = not body
            return {"type": "http.request", "body": body, "more_body": not has_ended}

        async def send(message):
            nonlocal is_started
            if message["type"] == "http.response.body":
                chunks.append(message["body"])
                return
            reason = werkzeug.http.HTTP_STATUS_CODES.get(message["status"], "unknown")
            headers = [(name.decode("latin1"), value.decode("latin1")) for name, value in message["headers"]]
            # as a WSGI server does: one that refused the headers takes others only with its exception
            exc_info = sys.exc_info() if is_started else None
            is_started = True
            start_response(f"{message['status']} {reason.upper()}", headers, exc_info)

        asyncio.run(asgi_app(scope_of(environ), receive, send))
        return chunks

    return wsgi_app


def scope_of(environ):
    """Return the ASGI scope of a request that a WSGI server gives in environ: see served_as_wsgi()."""
    root_path, client = environ.get("SCRIPT_NAME", ""), environ.get("REMOTE_ADDR")
    headers = [
        (name.removeprefix("HTTP_").replace("_", "-").lower().encode("latin1"), value.encode("latin1"))
        for name, value in environ.items()
        if name.startswith("HTTP_") or name in ("CONTENT_TYPE", "CONTENT_LENGTH")
    ]
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": environ["SERVER_PROTOCOL"].removeprefix("HTTP/"),
        "method": environ["REQUEST_METHOD"],
        "scheme": environ["wsgi.url_scheme"],
        "path": (root_path + environ.get("PATH_INFO", "")).encode("latin1").decode(errors="replace"),
        "root_path": root_path.encode("latin1").decode(errors="replace"),
        "query_string": environ.get("QUERY_STRING", "").encode("latin1"),
        "headers": headers,
        "client": (client, int(environ.get("REMOTE_PORT", 0))) if client else None,
        "server": (environ["SERVER_NAME"], int(environ["SERVER_PORT"])),
    }


def _client_for(site_name):
    """Return a client for one of the sites kept in test_sites."""

    def app_map_func(request):
        return "test_sites", site_name

    return cylinder.get_app(app_map_func, log_level=logging.DEBUG).test_client()


@pytest.fixture()
def remainder_site_client():
    return _client_for("remainder_site")


@pytest.fixture()
def head_site_client():
    return _client_for("head_site")


@pytest.fixture()
def static_site_client():
    return _client_for("static_site")


@pytest.fixture()
def inject_site_client():
    return _client_for("inject_site")


@pytest.fixture()
def return_site_client():
    return _client_for("return_site")


@pytest.fixture()
def carry_site_client():
    return _client_for("carry_site")


@pytest.fixture()
def close_site(caplog, protocol):
    """A client whose app_map registers a call_on_close callback, plus the list that callback appends to."""
    closed = []

    def app_map_func(request, response):
        response.call_on_close(lambda: closed.append(request.path))
        return "test_sites", "close_site"

    app = cylinder.get_app(app_map_func, log_level=logging.DEBUG, log_handler=caplog.handler)
    return SimpleNamespace(client=app.test_client(), closed=closed, protocol=protocol)

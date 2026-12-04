"""The app of get_asgi_app() under a real ASGI server: Uvicorn, in a process of its own, over a socket.

The other ASGI tests call the app with a receive() and a send() that they write themselves. These check that
a server reads the app as those tests do.
"""

import contextlib
import http.client
import os
import pathlib
import re
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

import cylinder

DATA = bytes(range(256)) * 1024

STREAM_PAGE = """import itertools
import pathlib

def main(response):
    def body():
        for _ in itertools.count():
            yield b"x" * 1024
    response.response = body()
    response.call_on_close(lambda: pathlib.Path({marker!r}).write_text("closed"))
    return response
"""


def _wait_for(condition, what):
    deadline = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < deadline, f"no {what} after 20 seconds"
        time.sleep(0.05)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """Start Uvicorn on a site under a root path. Its connect() opens a connection to it, and marker is the
    file that the cleanup of the streamed page writes. Uvicorn's log must have no error from the app."""
    root = tmp_path_factory.mktemp("uvicorn")
    marker = root / "closed"
    files = {
        "app/hello.page.get.py": "def main(request):\n    return request.root_path + request.path\n",
        "app/async_hello.page.get.py": "async def main():\n    return 'async hello'\n",
        "app/upload.page.post.py": "def main(request):\n    return str(len(request.get_data()))\n",
        "app/async_upload.page.post.py": "async def main(request):\n    return str(len(request.get_data()))\n",
        "app/bad_header.page.get.py": "def main(response):\n    response.headers['X-Bad'] = 'a\\x01b'\n    return response\n",
        "app/bad_status.page.get.py": "def main(response):\n    response.status_code = 600\n    return response\n",
        "app/bad_length.page.get.py": "def main(response):\n    response.headers['Content-Length'] = 'abc'\n    return response\n",
        "app/bad_coding.page.get.py": "def main(response):\n    response.headers['Transfer-Encoding'] = 'gzip'\n    return response\n",
        "app/files.tree.get.py": "from cylinder import static_file as main\n",
        "app/stream.page.get.py": STREAM_PAGE.format(marker=str(marker)),
        "cylinder_main.py": f"import cylinder\n\napp = cylinder.get_asgi_app(lambda: ({str(root)!r}, 'app'))\n",
    }
    for name, source in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(source)
    (root / "app" / "files").mkdir()
    (root / "app" / "files" / "data.bin").write_bytes(DATA)

    log = root / "uvicorn.log"
    command = [sys.executable, "-m", "uvicorn", "cylinder_main:app", "--app-dir", str(root), "--port", "0"]
    # --lifespan on: Uvicorn refuses to start an app that does not answer the lifespan messages
    command += ["--lifespan", "on", "--root-path", "/root"]
    paths = [str(pathlib.Path(cylinder.__file__).parent), os.environ.get("PYTHONPATH")]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))}
    with log.open("w") as log_file:
        process = subprocess.Popen(command, stdout=log_file, stderr=subprocess.STDOUT, env=env)
    try:
        _wait_for(lambda: process.poll() is not None or "Uvicorn running on" in log.read_text(), "server")
        assert process.poll() is None, log.read_text()
        port = int(re.search(r"Uvicorn running on http://127\.0\.0\.1:(\d+)", log.read_text())[1])

        def connect():
            return contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=20))

        yield SimpleNamespace(connect=connect, marker=marker)
    finally:
        process.terminate()
        process.wait(20)
    assert "Exception in ASGI application" not in log.read_text()


def _request(server, method, path, body=None, headers=None, **options):
    with server.connect() as connection:
        connection.request(method, path, body, headers or {}, **options)
        response = connection.getresponse()
        return response.status, response.headers, response.read()


def test_sync_and_async_pages_are_served_beneath_the_root_path(server):
    assert _request(server, "GET", "/hello")[::2] == (200, b"/root/hello")
    assert _request(server, "GET", "/async_hello")[::2] == (200, b"async hello")


@pytest.mark.parametrize("page", ["/upload", "/async_upload"])
@pytest.mark.parametrize("chunked", [False, True])
def test_body_is_read_with_or_without_a_content_length(server, page, chunked):
    body = iter([DATA] * 4) if chunked else DATA * 4

    assert _request(server, "POST", page, body, encode_chunked=chunked)[::2] == (200, str(len(DATA) * 4).encode())


def test_head_has_the_headers_of_a_get_and_no_body(server):
    status, headers, body = _request(server, "HEAD", "/hello")

    assert (status, headers["Content-Length"], body) == (200, str(len(b"/root/hello")), b"")


def test_static_file_answers_whole_range_and_conditional_requests(server):
    status, headers, body = _request(server, "GET", "/files/data.bin")
    assert (status, body) == (200, DATA)

    assert _request(server, "GET", "/files/data.bin", headers={"Range": "bytes=100-199"})[::2] == (206, DATA[100:200])
    assert _request(server, "GET", "/files/data.bin", headers={"If-None-Match": headers["ETag"]})[::2] == (304, b"")


@pytest.mark.parametrize("page", ["/bad_header", "/bad_status", "/bad_length", "/bad_coding"])
def test_head_that_uvicorn_refuses_is_a_500(server, page):
    # Given it, Uvicorn sent nothing at all, and closed the connection.
    assert _request(server, "GET", page)[0] == 500


def test_stream_stops_and_is_cleaned_up_when_the_client_leaves(server):
    # the page streams for ever, so its cleanup runs only if the app learns that the client has gone
    with server.connect() as connection:
        connection.request("GET", "/stream")
        assert connection.getresponse().read(10000) == b"x" * 10000

    _wait_for(server.marker.exists, "cleanup")

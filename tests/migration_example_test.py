"""The site in examples/migration, part of the way through its move from PHP: what Cylinder serves, and what it sends on."""

import gzip
import json
import socket
import sys
import threading
from pathlib import Path

import pytest
import werkzeug.serving
import werkzeug.test
from werkzeug.wrappers import Request, Response

import cylinder
import cylinder_cli

EXAMPLE = Path(__file__).parent.parent / "examples" / "migration"


@pytest.fixture()
def example(monkeypatch):
    """The example's modules, importable as its handler files import them."""
    monkeypatch.syspath_prepend(str(EXAMPLE))
    # the chat example has a cylinder_main of its own
    monkeypatch.delitem(sys.modules, "cylinder_main", raising=False)
    import cylinder_main

    return cylinder_main


class Client(werkzeug.test.Client):
    """A test client that says what address it is at, as a server does and Werkzeug's does not."""

    def open(self, *args, environ_base=None, buffered=True, **kwargs):
        environ_base = {"REMOTE_ADDR": "127.0.0.1", **(environ_base or {})}
        # a response that is read whole is closed, and with it the connection to the old site
        return super().open(*args, environ_base=environ_base, buffered=buffered, **kwargs)


@pytest.fixture()
def through(example, caplog):
    """Return a test client of the example, in front of a WSGI app that a server runs for the old site."""
    servers = []

    def client(old_site, make_app=example.make_app):
        server = werkzeug.serving.make_server("127.0.0.1", 0, old_site, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        app = make_app(example.connect(f"http://127.0.0.1:{server.port}"))
        app.logger.addHandler(caplog.handler)
        return Client(app)

    yield client
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def site(example, through):
    """The example in front of the stand-in for the PHP site, which it comes with."""
    import old_site

    return through(old_site.app)


@Request.application
def echo(request):
    """Answer with what reached the old site: the URL as it was sent, the headers, and the body."""
    received = {
        "uri": request.environ["REQUEST_URI"],
        "headers": dict(request.headers),
        "body": request.get_data(as_text=True),
    }
    return Response(json.dumps(received), mimetype="application/json")


def received(response):
    assert response.status_code == 200
    return response.get_json()


# The pages that have moved, and the rest


def test_a_page_with_a_file_of_its_own_is_served_by_cylinder(site):
    response = site.get("/contact.php")

    assert response.status_code == 200
    assert "Served by Cylinder" in response.text
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert site.get("/new.css").mimetype == "text/css"


def test_every_other_page_is_the_old_sites(site):
    home, about, missing = site.get("/"), site.get("/about.php"), site.get("/missing.php")

    assert (home.status_code, about.status_code, missing.status_code) == (200, 200, 404)
    assert all("Served by the old site" in each.text for each in (home, about, missing))
    # every cookie that the old site sets reaches the browser, though they share a header's name
    assert [cookie.partition(";")[0] for cookie in home.headers.getlist("Set-Cookie")] == ["PHPSESSID=1", "seen=1"]


def test_the_form_of_a_moved_page_still_posts_to_the_old_site(site, example):
    import old_site

    sent = site.post("/contact.php", data={"message": "Hello"})

    # the redirect is the browser's to follow
    assert (sent.status_code, sent.headers["Location"]) == (303, "/contact.php?sent=1")
    assert old_site.messages[-1] == "Hello"
    assert "Thank you" in site.get("/contact.php?sent=1").text


def test_a_url_that_cylinder_serves_in_no_spelling_is_the_old_sites(site, through):
    # no page handler sees such a URL, so the early hook sends it on, with its body
    sent = received(through(echo).post("/forms//apply/?step=2", data="name=Ada"))

    assert "Served by the old site" in site.get("/news/").text
    assert (sent["uri"], sent["body"]) == ("/forms//apply/?step=2", "name=Ada")


# What is sent on, and what comes back


def test_the_url_reaches_the_old_site_as_it_was_sent(through):
    client = through(echo)

    assert received(client.get("/files/a%3Fb%20c%C3%A9"))["uri"] == "/files/a%3Fb%20c%C3%A9"
    assert received(client.get("/search.php?q=a%2Fb&page=2"))["uri"] == "/search.php?q=a%2Fb&page=2"


def test_the_old_site_gets_the_body_and_who_asked(through):
    client = through(echo)
    client.set_cookie("seen", "1", domain="www.example.com")
    headers = {"X-Forwarded-For": "203.0.113.9", "Connection": "X-Secret", "X-Secret": "1"}

    sent = received(client.post("/apply.php", base_url="https://www.example.com", data="name=Ada", headers=headers))

    assert sent["body"] == "name=Ada"
    assert sent["headers"]["Cookie"] == "seen=1"
    # the old site builds its links from the name that the browser asked for
    assert sent["headers"]["Host"] == "www.example.com"
    # what a client says of the hops before it is not passed on, and neither is what is for this hop alone
    assert {name: value for name, value in sent["headers"].items() if name.startswith("X-")} == {
        "X-Forwarded-For": "127.0.0.1",
        "X-Forwarded-Proto": "https",
        "X-Forwarded-Host": "www.example.com",
    }


def test_the_test_client_of_the_documentation_reaches_the_old_site_too(through):
    # app.test_client(), unlike a server, says no address that the request came from
    plain = through(echo).application.test_client()

    assert "X-Forwarded-For" not in received(plain.get("/about.php", buffered=True))["headers"]


def test_what_cylinder_set_before_the_answer_stays_where_the_answer_says_nothing_of_it(example, through):
    import old_site as stand_in

    def make_app(old_site):
        def app_map(request, response):
            # as a session that app_map() keeps, and a hook's header
            response.set_cookie("session", "s1")
            response.headers.update({"X-Request-Id": "r1", "Content-Language": "fr"})
            response.mimetype = "application/json"
            return example.HERE / "webapps", "site", {"old_site": old_site, "render": example.render}

        return cylinder.get_app(app_map)

    home = through(stand_in.app, make_app).get("/")

    cookies = [cookie.partition(";")[0] for cookie in home.headers.getlist("Set-Cookie")]
    assert cookies == ["session=s1", "PHPSESSID=1", "seen=1"]
    assert home.headers["X-Request-Id"] == "r1"
    # what describes a body is the old site's, whose body this is
    assert home.headers.getlist("Content-Type") == ["text/html; charset=utf-8"]
    assert "Content-Language" not in home.headers


def test_the_answer_comes_back_as_it_is(through):
    body = gzip.compress(b"<p>Hello</p>")

    @Request.application
    def old_site(request):
        response = Response(body, status=410, headers={"Content-Encoding": "gzip", "X-Powered-By": "PHP"})
        response.headers.add("Set-Cookie", "a=1")
        response.headers.add("Set-Cookie", "b=2")
        return response

    answer = through(old_site).get("/gone.php")

    assert (answer.status_code, answer.data, answer.headers["X-Powered-By"]) == (410, body, "PHP")
    assert (answer.headers["Content-Encoding"], answer.headers.getlist("Set-Cookie")) == ("gzip", ["a=1", "b=2"])
    # the server that sends the answer on gives it a Date and a Server of its own
    assert "Date" not in answer.headers and "Server" not in answer.headers


def test_the_answer_is_sent_on_as_it_comes(through):
    rest = threading.Event()

    def pieces():
        yield b"first"
        rest.wait(5)
        yield b"second"

    answer = through(Response(pieces())).get("/report.php", buffered=False)
    sent = iter(answer.response)

    assert next(sent) == b"first"
    rest.set()
    assert b"".join(sent) == b"second"
    answer.close()


def test_an_old_site_that_does_not_answer_is_a_502(example, caplog):
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        port = unused.getsockname()[1]
    app = example.make_app(example.connect(f"http://127.0.0.1:{port}"))
    app.logger.addHandler(caplog.handler)

    assert Client(app).get("/about.php").status_code == 502
    assert "The old site did not answer" in caplog.text


def test_an_old_site_can_be_reached_over_https(example):
    connection = example.connect("https://old.example.com")()

    assert (type(connection).__name__, connection.host, connection.port) == ("HTTPSConnection", "old.example.com", 443)


def test_the_command_finds_nothing_wrong(monkeypatch, capsys):
    monkeypatch.chdir(EXAMPLE)

    assert cylinder_cli.main(["check"]) == 0
    assert capsys.readouterr().out.endswith("Found nothing wrong.\n")

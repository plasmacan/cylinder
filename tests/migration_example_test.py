"""The site in examples/migration, part of the way through its move from PHP: what Cylinder serves, and what it sends on."""

import gzip
import http.client
import io
import json
import re
import socket
import sys
import threading
from pathlib import Path

import pytest
import werkzeug.exceptions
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
    assert (response.headers["X-Content-Type-Options"], response.headers["Referrer-Policy"]) == ("nosniff", "no-referrer")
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
    with socket.create_server(("127.0.0.1", 0)) as listener:
        # it takes the connection, and closes it with no answer
        threading.Thread(target=lambda: listener.accept()[0].close(), daemon=True).start()
        app = example.make_app(example.connect(f"http://127.0.0.1:{listener.getsockname()[1]}"))
        app.logger.addHandler(caplog.handler)

        assert Client(app).get("/about.php").status_code == 502
    assert "The old site did not answer" in caplog.text


def test_an_old_site_can_be_reached_over_https(example):
    connection = example.connect("https://old.example.com")()

    assert (type(connection).__name__, connection.host, connection.port) == ("HTTPSConnection", "old.example.com", 443)


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:8081/legacy", "http://user:secret@127.0.0.1:8081", "http://127.0.0.1:8081/?x=1"]
)
def test_old_site_is_given_by_its_address_alone(example, url):
    # a path of its own would be lost, since each request goes to the path that it has here
    with pytest.raises(ValueError, match="the address of the old site alone") as refused:
        example.connect(url)

    assert "secret" not in str(refused.value)



def test_old_site_with_a_port_that_is_no_number_is_refused_at_start(example):
    with pytest.raises(http.client.InvalidURL, match="80a1"):
        example.connect("http://127.0.0.1:80a1")
    assert example.connect("http://127.0.0.1:8081/")().host == "127.0.0.1"


def test_an_upload_is_sent_on_as_it_comes(through):
    first = threading.Event()

    @Request.application
    def old_site(request):
        start = request.stream.read(5)
        first.set()
        return Response(start + request.stream.read())

    class Upload(io.RawIOBase):
        """A body whose second piece comes only once the old site has the first, as a large upload's does."""

        pieces = [b"first", b"second"]

        def readable(self):
            return True

        def readinto(self, buffer):
            if len(self.pieces) == 1 and not first.wait(5):
                raise AssertionError("the old site was sent nothing until all of the body had come")
            piece = self.pieces.pop(0) if self.pieces else b""
            buffer[: len(piece)] = piece
            return len(piece)

    # given to the app as a server gives it, since the test client measures a body by seeking in it
    environ = werkzeug.test.EnvironBuilder("/upload.php", method="POST").get_environ()
    environ.update({"wsgi.input": Upload(), "CONTENT_LENGTH": "11", "REMOTE_ADDR": "127.0.0.1"})
    body, status, _ = werkzeug.test.run_wsgi_app(through(old_site).application, environ, buffered=True)

    assert (status, b"".join(body)) == ("200 OK", b"firstsecond")


def test_upload_that_breaks_off_closes_the_connection_to_the_old_site(through, monkeypatch):
    @Request.application
    def old_site(request):
        return Response(request.get_data())

    class Broken(io.RawIOBase):
        """A visitor's upload that breaks off after its first piece."""

        pieces = [b"first"]

        def readable(self):
            return True

        def readinto(self, buffer):
            if not self.pieces:
                raise werkzeug.exceptions.ClientDisconnected()
            buffer[:5] = self.pieces.pop()
            return 5

    closed, close = [], http.client.HTTPConnection.close

    def recorded(connection):
        closed.append(connection.host)
        close(connection)

    monkeypatch.setattr(http.client.HTTPConnection, "close", recorded)
    environ = werkzeug.test.EnvironBuilder("/upload.php", method="POST").get_environ()
    environ.update({"wsgi.input": Broken(), "CONTENT_LENGTH": "11", "REMOTE_ADDR": "127.0.0.1"})
    body, status, _ = werkzeug.test.run_wsgi_app(through(old_site).application, environ, buffered=True)

    assert status.startswith("400")
    assert closed == ["127.0.0.1"]


def test_text_of_the_moved_pages_is_readable_in_both_themes():
    css = (EXAMPLE / "webapps" / "site" / "new.css").read_text(encoding="utf-8")
    light, dark = (dict(re.findall(r"--(\w+): (#[0-9a-f]{6});", part)) for part in css.split("@media")[:2])
    assert light.keys() == dark.keys() == {"text", "muted", "page", "card", "accent"}
    for c in (light, dark):
        # the text of a card and of the page, links, the button's label, and the footer
        pairs = [(c["text"], c["card"]), (c["text"], c["page"]), (c["accent"], c["card"]), (c["card"], c["accent"])]
        for text, background in [*pairs, (c["muted"], c["page"])]:
            lighter, darker = sorted((luminance(text), luminance(background)), reverse=True)
            assert (lighter + 0.05) / (darker + 0.05) >= 4.5, (text, background)


def luminance(colour):
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_the_command_finds_nothing_wrong(monkeypatch, capsys):
    monkeypatch.chdir(EXAMPLE)

    assert cylinder_cli.main(["check"]) == 0
    assert capsys.readouterr().out.endswith("Found nothing wrong.\n")

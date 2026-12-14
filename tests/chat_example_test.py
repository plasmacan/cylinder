"""The chat room in examples/chat: its pages, its API, its stream, and its admin."""

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import werkzeug.test
from werkzeug.wrappers import Response

EXAMPLE = Path(__file__).parent.parent / "examples" / "chat"
WEBAPP = EXAMPLE / "webapps" / "chat"


@pytest.fixture()
def example(tmp_path, monkeypatch):
    """The example's modules, importable as its handler files import them."""
    monkeypatch.syspath_prepend(str(EXAMPLE))
    # the other examples have a cylinder_main of their own
    monkeypatch.delitem(sys.modules, "cylinder_main", raising=False)
    # the module makes an app as it is imported, which is given a database of its own
    monkeypatch.setenv("CHAT_DATABASE", str(tmp_path / "imported.sqlite3"))
    import chatroom
    import cylinder_main

    monkeypatch.setattr(chatroom, "HEARTBEAT", 0.01)
    return cylinder_main


class Client(werkzeug.test.Client):
    """A test client that acts as a server does where Werkzeug's does not.

    It says what address it is at, and it closes a response once it has read all of it, so that the connection that
    app_map() opens for each request is closed. Since Python 3.13 a connection that is left to the garbage collector
    is a ResourceWarning, which fails a test. A test that reads a stream asks for it unbuffered, and closes it.
    """

    def open(self, *args, environ_base=None, buffered=True, **kwargs):
        environ_base = {"REMOTE_ADDR": "127.0.0.1", **(environ_base or {})}
        return super().open(*args, environ_base=environ_base, buffered=buffered, **kwargs)


@pytest.fixture()
def chat(example, tmp_path, caplog):
    app = example.make_app(tmp_path / "chat.sqlite3")
    app.logger.addHandler(caplog.handler)
    return Client(app)


def post(client, username, text, **kwargs):
    return client.post("/api/chat/messages", json={"username": username, "text": text}, **kwargs)


def sign_in(client, password="admin"):
    return client.post("/api/session", json={"password": password})


def ban(client, kind, value):
    return client.post("/api/admin/bans", json={"kind": kind, "value": value})


def data(chunk):
    """The JSON of a server-sent event."""
    return json.loads(chunk.decode().split("data: ")[1])


def first_message(stream):
    """The JSON of the first event of a stream, after the comments that come before it."""
    return data(next(chunk for chunk in stream.response if not chunk.startswith(b":")))


def test_pages_have_strict_security_headers(chat):
    for path in ("/", "/admin", "/api", "/nothing"):
        response = chat.get(path)
        assert response.mimetype == "text/html"
        policy = response.headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy
        assert "unsafe" not in policy
        assert response.headers["X-Frame-Options"] == "DENY"
        assert response.headers["Referrer-Policy"] == "no-referrer"
        assert "Strict-Transport-Security" not in response.headers

    page = chat.get("/")
    nonce = re.search(r"'nonce-([\w-]+)'", page.headers["Content-Security-Policy"])[1]
    assert f'nonce="{nonce}"' in page.text
    assert nonce not in chat.get("/").headers["Content-Security-Policy"]
    assert chat.get("/", base_url="https://localhost").headers["Strict-Transport-Security"]


def test_a_stray_slash_is_sent_on(chat):
    assert chat.get("/api/").headers["Location"] == "/api"
    assert chat.get("/api/?tag=chat").headers["Location"] == "/api?tag=chat"


def test_vendored_files_are_kept_a_year(chat):
    vendored = chat.get("/static/vendor/alpine-csp-3.17.5.min.js.br")
    assert vendored.headers["Content-Encoding"] == "br"
    assert vendored.headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert chat.get("/static/page.js").headers["Cache-Control"] == "no-cache"


def test_every_file_that_a_page_names_is_served(chat):
    for template in (EXAMPLE / "templates").glob("*.html"):
        for path in re.findall(r'(?:src|href)="(/static/[^"]+)"', template.read_text(encoding="utf-8")):
            assert chat.get(path).status_code == 200, path

    swagger = chat.get("/static/vendor/swagger-ui-5.34.1/swagger-ui-bundle.js.br")
    # Python's own table says text/javascript from 3.12, and application/javascript before: a browser runs either
    assert swagger.mimetype in ("text/javascript", "application/javascript")
    assert swagger.headers["Content-Encoding"] == "br"


def test_errors_are_pages_and_in_the_api_json(chat):
    page = chat.get("/nothing")
    assert page.status_code == 404
    assert "There is no page at this address." in page.text

    api = chat.get("/api/nothing")
    assert api.status_code == 404
    assert api.json["error"].startswith("The requested URL was not found")
    assert api.headers["Cache-Control"] == "no-store"
    assert chat.delete("/api/chat/messages").status_code == 405


def test_a_crash_is_answered_with_its_request_id(example, chat, monkeypatch):
    sign_in(chat)
    monkeypatch.setattr(example.Store, "bans", lambda self: 1 / 0)
    response = chat.get("/api/admin")
    assert response.status_code == 500
    assert re.fullmatch(r"Something went wrong\. To report it, quote req_\w+\.", response.json["error"])

    # the page's own 500, tested as a function
    spec = importlib.util.spec_from_file_location("handler", EXAMPLE / "webapps" / "chat.500.py")
    handler = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(handler)
    response = Response()
    body = handler.main(response, example.render_template, "a-nonce", "req_123")
    assert response.mimetype == "text/html"
    assert "To report it, quote req_123." in body
    assert 'nonce="a-nonce"' in body


def test_a_stream_starts_at_once(chat, monkeypatch):
    """A WSGI server sends the headers with the first piece of the body, so EventSource opens only then."""
    import chatroom

    monkeypatch.setattr(chatroom.Bell, "wait", lambda self, rings: pytest.fail("waited before it said anything"))
    stream = chat.get("/api/chat/events", buffered=False)
    assert next(iter(stream.response)).startswith(b":")  # a comment, which EventSource ignores
    stream.close()


def test_messages_are_streamed_and_resumed(chat):
    assert chat.head("/api/chat/events").status_code == 200

    stream = chat.get("/api/chat/events", buffered=False)
    assert stream.mimetype == "text/event-stream"
    chunks = iter(stream.response)
    assert next(chunks) == b": open\n\n"
    assert next(chunks) == b": ping\n\n"  # nothing has been said yet

    assert post(chat, "ada", "Hello").status_code == 204
    first = next(chunks)
    assert first.startswith(b"id: 1\n")
    assert data(first) == {"id": 1, "username": "ada", "text": "Hello", "at": data(first)["at"]}

    post(chat, "grace", "  Hi Ada  ")  # rings while the stream is still sending the first
    assert data(next(chunks))["text"] == "Hi Ada"
    stream.close()

    # EventSource sends the id of the last event that it had when it reconnects
    resumed = chat.get("/api/chat/events", headers={"Last-Event-ID": "1"}, buffered=False)
    assert first_message(resumed)["id"] == 2
    resumed.close()


def test_what_a_message_must_be(chat):
    assert chat.post("/api/chat/messages", data="text=hi").status_code == 415
    # api.hook.early.py turns a form's body away for every URL under /api, before any page is looked for
    assert (chat.post("/api/nothing", data="text=hi").status_code, chat.post("/api/nothing", json={}).status_code) == (415, 404)
    assert chat.post("/api/chat/messages", json=["ada", "hi"]).status_code == 400
    assert post(chat, "a", "hi").status_code == 400
    assert post(chat, "ada lovelace", "hi").status_code == 400
    assert post(chat, "ada", "   ").status_code == 400
    assert post(chat, "ada", "x" * 501).status_code == 400
    assert post(chat, "ada", "x" * 500).status_code == 204


def test_the_admin_signs_in_and_changes_the_password(chat, caplog):
    assert chat.get("/api/session").json == {"admin": False}
    assert chat.get("/api/admin").status_code == 401
    assert sign_in(chat, "wrong").status_code == 401
    assert "A wrong admin password from 127.0.0.1" in caplog.text

    assert sign_in(chat).status_code == 204
    assert chat.get("/api/session").json == {"admin": True}
    assert chat.get("/api/admin").json == {"default_password": True, "bans": []}

    assert chat.put("/api/admin/password", json={"password": "short"}).status_code == 400
    assert chat.put("/api/admin/password", json={"password": "a long passphrase"}).status_code == 204
    assert chat.get("/api/admin").json["default_password"] is False

    assert chat.delete("/api/session").status_code == 204
    assert chat.get("/api/admin").status_code == 401
    assert sign_in(chat).status_code == 401
    assert sign_in(chat, "a long passphrase").status_code == 204


def test_the_admin_sees_where_each_message_came_from(chat):
    sign_in(chat)
    post(chat, "ada", "Hello", environ_base={"REMOTE_ADDR": "203.0.113.7"})
    stream = chat.get("/api/admin/events", buffered=False)
    assert first_message(stream)["ip"] == "203.0.113.7"
    stream.close()


def test_bans(chat, caplog):
    sign_in(chat)
    assert ban(chat, "username", "Grace").status_code == 204
    assert post(chat, "grace", "hi").status_code == 403  # in any letter case
    assert ban(chat, "ip", " 203.0.113.7 ").status_code == 204
    assert "Banned the ip 203.0.113.7" in caplog.text

    banned = {"REMOTE_ADDR": "203.0.113.7"}
    assert post(chat, "ada", "hi", environ_base=banned).status_code == 403
    assert chat.get("/api/chat/events", environ_base=banned).status_code == 403
    assert post(chat, "ada", "hi").status_code == 204

    bans = chat.get("/api/admin").json["bans"]
    assert [(each["kind"], each["value"]) for each in bans] == [("ip", "203.0.113.7"), ("username", "Grace")]
    assert chat.delete(f"/api/admin/bans/{bans[1]['id']}").status_code == 204
    assert post(chat, "grace", "hi").status_code == 204

    assert ban(chat, "email", "grace@example.com").status_code == 400
    assert ban(chat, "ip", "   ").status_code == 400


def test_the_openapi_document_lists_every_endpoint(chat):
    document = chat.get("/api/openapi.json").json
    documented = {(path, method) for path, methods in document["paths"].items() for method in methods}
    served = set()
    for file in (WEBAPP / "api").rglob("*.page.*.py"):
        path, method = re.fullmatch(r"(.+)\.page\.(\w+)\.py", file.relative_to(WEBAPP).as_posix()).groups()
        served.add((f"/{path}", method))
    assert documented == served - {("/api/openapi.json", "get")}


def test_pages_use_only_the_theme_colours():
    palette = re.compile(
        r"\b(?:bg|text|border|divide|ring|outline|fill|stroke)-(?:slate|gray|zinc|neutral|stone|red|orange|"
        r"amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose|black|"
        r"white)\b|-\[#"
    )
    for path in [*(EXAMPLE / "templates").glob("*.html"), *(WEBAPP / "static").glob("*.js")]:
        assert not palette.search(path.read_text(encoding="utf-8")), path


def luminance(colour):
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def tint(colour, base, alpha=0.15):
    """colour at alpha over base, as bg-accent/15 draws it."""
    mixed = (round(alpha * int(colour[i : i + 2], 16) + (1 - alpha) * int(base[i : i + 2], 16)) for i in (1, 3, 5))
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def test_text_is_readable_in_both_themes():
    css = (WEBAPP / "static" / "page.css").read_text(encoding="utf-8")
    light, dark = (dict(re.findall(r"--(\w+): (#[0-9a-f]{6});", part)) for part in css.split("@media")[:2])
    assert light.keys() == dark.keys()
    for c in (light, dark):
        pairs = [
            (c["text"], c["page"]),
            (c["text"], c["card"]),
            (c["muted"], c["page"]),
            (c["muted"], c["card"]),
            (c["accent"], c["card"]),
            (c["card"], c["accent"]),  # a button, and your own messages
            (c["danger"], c["page"]),
            (c["accent"], tint(c["accent"], c["page"])),  # the initials beside a message
            (c["danger"], tint(c["danger"], c["page"])),  # the kind of a ban
            (c["text"], tint(c["warn"], c["card"])),  # the default password's warning
        ]
        for text, background in pairs:
            lighter, darker = sorted((luminance(text), luminance(background)), reverse=True)
            assert (lighter + 0.05) / (darker + 0.05) >= 4.5, (text, background)

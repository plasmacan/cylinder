# Testing

A Cylinder app is easy to test for the same reason it is easy to read: a request goes to one file, and that
file is a plain function. The app of `get_app()` comes with a test client, so tests exercise the real
routing, hooks, and error handlers without starting a server. A site served by an ASGI server is
[tested with it too](async.md#testing).

## The test client

`app.test_client()` returns a
[Werkzeug test client](https://werkzeug.palletsprojects.com/en/stable/test/#werkzeug.test.Client). It sends
requests straight to the app, in the same process.

Here is an example using [pytest](https://docs.pytest.org/en/stable/) that tests the app from the
[Quickstart](quickstart.md).

`conftest.py`:

```python
import pathlib

import pytest
import cylinder

WEBAPPS = pathlib.Path(__file__).parent / "my_webapps"

@pytest.fixture()
def webapp1_app(caplog):
    def app_map(request):
        return WEBAPPS, "webapp1"

    app = cylinder.get_app(app_map, log_handler=caplog.handler)

    # other setup can go here

    yield app

    # cleanup or reset logic can go here

```

`webapp1_test.py`:

```python
def test_root(webapp1_app, caplog):
    webapp1_client = webapp1_app.test_client()

    response = webapp1_client.get("/")

    assert response.status_code == 200
    assert response.data == b"Hello World!"
    assert "request completed" in caplog.text

```

`conftest.py` sits beside `my_webapps` and finds it from its own path, as
[in production](deployment.md#find-the-webapps-without-relying-on-the-working-directory), so `pytest` runs
from any directory.

## Sending different kinds of request

The client has a method for each HTTP verb, and `open()` for anything else:

```python
client.get("/users?lname=Smith")
client.post("/users", data={"name": "Ada"})
client.post("/API/users", json={"name": "Ada"})
client.get("/admin", headers={"X-Admin-Token": "secret"})
client.head("/assets/logo.png")
client.open("/foo/bar", method="MOVE")
```

The response has `status_code`, `headers`, `data`, and, for JSON bodies sent with a JSON content type,
`json`. Cookies set by the app are kept by the client and sent with later requests, so a test can walk
through a login.

## Testing with different dependencies

Tests supply their own `app_map()`, so they can pass different
[extra parameters](composition.md#extra-parameters-on-main) from the ones production uses:

```python
@pytest.fixture()
def client():
    fake_users = {"1": {"id": "1", "name": "Ada"}}

    def app_map(request):
        return WEBAPPS, "webapp1", {"users": fake_users}

    return cylinder.get_app(app_map).test_client()
```

Nothing has to be patched or mocked. The handler asked for `users` by name and receives whatever the test
provides.

## Asserting on log output

Passing pytest's `caplog.handler` as the `log_handler` sends Cylinder's log records to pytest, so a test
can assert on them, as the first example does.

Cylinder writes each log record as it is logged, so the lines of a request are in `caplog` as soon as the
request returns. A test can check them on the next line.

The handler keeps the formatter that pytest gave it, so `caplog.text` is in pytest's format and not in
[Cylinder's](operations.md#where-logs-go). The message of each record is the same in both.

## Cleanup callbacks

Functions registered with [`response.call_on_close()`](composition.md#cleaning-up-after-a-request) run when
the server closes the response. With the test client, that happens when the test calls `response.close()`:

```python
def test_connection_is_closed(client):
    response = client.get("/")
    response.close()
    # assert that the cleanup happened
```

## Testing a handler directly

A handler is a function, so a unit test can also call it with no client at all:

```python
import importlib.util
from werkzeug.wrappers import Response

def load(path):
    spec = importlib.util.spec_from_file_location("handler", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def test_welcome():
    handler = load("my_webapps/webapp1/welcome.page.get.py")
    response = handler.main(Response(), {"site_name": "Test Site"})
    assert response.data == b"Welcome to Test Site"
```

Handler filenames contain dots, so they cannot be imported with an `import` statement; the helper above
loads one by path. Most projects find the test client covers everything they need, and it has the advantage
of testing the routing too.

## Beyond the test client

Three tools check what tests leave out, each from another side:

-   **[`cylinder check`](cli.md)** reads every handler file and runs none of them, so it finds a mistake on
    a URL that no test asks for: `cylinder check`, in the folder of `cylinder_main.py`.
-   **Mozilla's [HTTP Observatory](https://developer.mozilla.org/en-US/observatory/)** scans the headers of
    a running site, such as its Content-Security-Policy and cookies:
    `npx @mdn/mdn-http-observatory localhost:8080/about`.
-   **Google's [Lighthouse](https://developer.chrome.com/docs/lighthouse)** loads a page in Chrome and
    scores its performance, accessibility, best practices, and SEO, on a phone and on a desktop:
    `npx lighthouse http://localhost:8080/about`, and again with `--preset=desktop`.

Run `cylinder check` in CI with the tests, as [On every change](cli.md#on-every-change) shows, and the
other two on the pages that visitors see. Aim for:

-   **Observatory:** every test passed. The two that need HTTPS pass once the site is served with it.
-   **Lighthouse,** on a phone and a desktop: at least 90 for performance, and 100 for accessibility, best
    practices, and SEO. A page that is kept out of search engines, such as an admin page, has no SEO
    target.

Lighthouse loads a page in its light colours only. Where the pages have a dark theme too, a test checks the
contrast of its text, as
[the chat example's tests](https://github.com/plasmacan/cylinder/blob/main/tests/chat_example_test.py) do.

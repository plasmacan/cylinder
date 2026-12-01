# Quickstart

This page takes you from an empty directory to a small site with two pages, a form handler, a shared
header, and a custom error page. Each step adds one file.

## Install

Cylinder needs Python 3.10 or newer. Install it together with a WSGI server:

```bash
pip install cylinder waitress
```

Cylinder works with any WSGI server. These pages use [Waitress](https://pypi.org/project/waitress/) because
it runs on every platform.

## Step 1: a page

Create this layout:

```text
my_project
    |-- cylinder_main.py
    |-- /my_webapps
        |-- webapp1.ex.get.py
```

`cylinder_main.py` creates the app and tells Cylinder which webapp should handle each request:

```python
import cylinder
import waitress

def main():
    app = cylinder.get_app(app_map)
    waitress.serve(app, host="127.0.0.1", port=8080)

def app_map(request):
    # app_map() returns:
    # 1) the directory that holds your webapps
    # 2) the name of the webapp that should handle this request
    return "my_webapps", "webapp1"

if __name__ == "__main__":
    main()
```

`webapp1.ex.get.py` handles `GET /`:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

Start it from the `my_project` directory:

```bash
python cylinder_main.py
```

Open <http://127.0.0.1:8080>. You should see `Hello World!`.

The filename did the routing. `webapp1` is the name of the webapp, `.ex` marks the file as a page handler,
and `.get` is the HTTP method it answers.

## Step 2: a second page

Add a file whose path matches the URL you want, in a directory named after the webapp:

```text
my_project
    |-- cylinder_main.py
    |-- /my_webapps
        |-- webapp1.ex.get.py
        |-- /webapp1
            |-- /foo
                |-- bar.ex.get.py
```

`bar.ex.get.py`:

```python
def main(response):
    response.data = "Hello Bar!"
    return response
```

Open <http://127.0.0.1:8080/foo/bar>. You did not restart anything: Cylinder loads handler files when a
request arrives.

That covers handler files. Once handlers import modules of your own, a change to one of those needs a
restart, and [a reloading server](operations.md#restarting-automatically-during-development) does it for
you.

## Step 3: another HTTP method

To accept a `POST` at the same URL, add a file with `.post` in its name:

```text
            |-- /foo
                |-- bar.ex.get.py
                |-- bar.ex.post.py
```

`bar.ex.post.py`:

```python
def main(request, response):
    name = request.form.get("name", "stranger")
    response.data = f"Thanks, {name}"
    return response
```

This handler asks for `request` as well as `response`. A handler names the things it needs as parameters,
in any order, and Cylinder passes them in. `request` is a normal
[Werkzeug Request](https://werkzeug.palletsprojects.com/en/stable/wrappers/#werkzeug.wrappers.Request).

Try it:

```bash
curl -d "name=Ada" http://127.0.0.1:8080/foo/bar
```

## Step 4: a header on every page

A hook is a file that runs before or after the handlers in its part of the tree. Add a late hook at the
root of the site:

```text
    |-- /my_webapps
        |-- webapp1.ex.get.py
        |-- webapp1.lh.default.py
```

`webapp1.lh.default.py`:

```python
def main(response):
    response.headers["X-Frame-Options"] = "DENY"
    return response
```

`.lh` marks a late hook, and `.default` means it runs for every HTTP method. Every response from the site
now carries that header, including the pages you wrote before the hook existed.

## Step 5: a real 404

Try <http://127.0.0.1:8080/no/such/page>. You get `Hello World!`, because a handler also answers for every
path beneath it that has no closer match. The root handler is the closest match for a URL nobody wrote a
file for.

A handler can ask what was left over. `remainder` is the list of path segments that come after the part of
the URL the handler's file matched. Change `webapp1.ex.get.py` to refuse them:

```python
def main(response, remainder, abort):
    if remainder:
        abort(404)
    response.data = "Hello World!"
    return response
```

Now the unknown URL returns Werkzeug's plain `404` page. To use your own, add an error handler file named
after the status code:

```text
    |-- /my_webapps
        |-- webapp1.404.py
        |-- webapp1.ex.get.py
        |-- webapp1.lh.default.py
```

`webapp1.404.py`:

```python
def main(request, response):
    response.data = f"Nothing lives at {request.path}"
    return response
```

The response still has the `404` status. The file only decides what it says.

## What you built

```text
my_project
    |-- cylinder_main.py
    |-- /my_webapps
        |-- webapp1.404.py             every 404 on the site
        |-- webapp1.ex.get.py          GET /
        |-- webapp1.lh.default.py      runs after every request
        |-- /webapp1
            |-- /foo
                |-- bar.ex.get.py      GET /foo/bar
                |-- bar.ex.post.py     POST /foo/bar
```

Six files, and the listing tells you what the site does. That stays true as the site grows.

## Where to go next

-   [Routing](routing.md) explains exactly how a URL is matched to a file, including static files and URLs
    with dynamic parts such as `/users/123`.
-   [Handlers](handlers.md) covers the request and response objects and everything a handler can ask for.
-   [Hooks](hooks.md) shows how to put authentication in one file.
-   [Composing an application](composition.md) adds templates, a database, and sessions.
-   [Building a JSON API](json-apis.md) puts the pieces together for an API.

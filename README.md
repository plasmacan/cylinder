# Plasma Cylinder

[![code testing](https://github.com/plasmacan/cylinder/actions/workflows/testing.yaml/badge.svg)](https://github.com/plasmacan/cylinder/actions/workflows/testing.yaml)
[![CodeQL](https://github.com/plasmacan/cylinder/actions/workflows/codeql.yaml/badge.svg)](https://github.com/plasmacan/cylinder/actions/workflows/codeql.yaml)
[![code coverage](https://img.shields.io/endpoint?url=https://plasmacan.github.io/cylinder/shields/covered_shield.json)](https://plasmacan.github.io/cylinder/reports/coverage.txt)
[![code quality](https://img.shields.io/endpoint?url=https://plasmacan.github.io/cylinder/shields/quality_shield.json)](https://plasmacan.github.io/cylinder/reports/ruff-report.txt)
[![PyPI version](https://badge.fury.io/py/cylinder.svg)](https://badge.fury.io/py/cylinder)

**A small web framework for WSGI and ASGI, where the filesystem is the routing table.**

Cylinder is built on [Werkzeug](https://werkzeug.palletsprojects.com) and adds one opinion: a URL is
handled by the file whose path matches it. There is no route table to maintain and no decorators to hunt
for. To find the code behind `/foo/bar`, open `foo/bar`.

The whole framework is a single file with
[less than 650 lines of code](https://github.com/plasmacan/cylinder/blob/main/src/cylinder.py), so you can
read it in one sitting.

## Why Cylinder

Flask and FastAPI attach a URL to a function with a decorator, and Django lists its URLs in code. Either
way, you find the code behind a URL by searching for it. Cylinder has nothing to register: the directory
tree is the list of routes.

-   **You open the code for a URL without searching.** The handler for `/store/orders` is
    `store/orders.page.get.py`, in a project with ten pages or ten thousand. A directory listing shows
    every URL that exists.
-   **It grows by adding files.** "Small" describes the framework, not what you can build with it. Adding a
    page is adding a file, and there is no route table or registration module that every feature edits and
    every merge collides in. See
    [Large applications](https://plasmacan.github.io/cylinder/large-applications/).
-   **A handler's signature says what it uses.** A handler is a function, plain or `async def`. It is
    passed Werkzeug's own `request` and `response`, and anything else it names. There is no application
    context, no global `request` to import, and nothing to subclass.
-   **No restart while you work.** Handler files are loaded when a request arrives, so an edit takes effect
    on the next request, with no file watcher or development mode. For the modules they import,
    [a reloading server](https://plasmacan.github.io/cylinder/operations/#restarting-automatically-during-development)
    restarts the app for you.
-   **Structure without a full stack.** A microframework leaves each team to invent its own layout, and a
    full stack framework brings layers that you may not want. Cylinder gives a team one obvious place for
    each page, hook, and error handler, and leaves templates, databases, and sessions to the libraries you
    already use.
-   **It suits AI coding assistants.** The same properties mean an assistant can find the right file
    without searching and change it with very little context. See
    [AI assistants](https://plasmacan.github.io/cylinder/ai-assistants/).

Cylinder is not the only file-based router. How it compares with the others is further down this page.

## Install

```bash
pip install cylinder waitress
```

Cylinder works with any WSGI server, and with any ASGI server through
[`get_asgi_app()`](https://plasmacan.github.io/cylinder/deployment/#running-under-an-asgi-server). The
examples use [Waitress](https://pypi.org/project/waitress/).

## A complete app in two files

```text
my_project
    |-- cylinder_main.py
    |-- /my_webapps
        |-- webapp1.page.get.py
```

`cylinder_main.py` creates the app and says which webapp handles each request:

```python
import cylinder
import waitress

def app_map(request):
    # return the directory that holds your webapps, and the webapp to use
    return "my_webapps", "webapp1"

app = cylinder.get_app(app_map)
waitress.serve(app, host="127.0.0.1", port=8080)
```

`webapp1.page.get.py` handles `GET /`:

```python
def main(response):
    response.data = "Hello World!"
    return response
```

Run `python cylinder_main.py` and open <http://127.0.0.1:8080>.

## How a URL finds its file

Each filename says what the file is for and which HTTP method it answers. Cylinder picks the most specific
file that matches the request.

| File                                             | What it does                                       |
| ------------------------------------------------ | -------------------------------------------------- |
| `my_webapps/webapp1.page.get.py`                 | Handles `GET /`                                    |
| `my_webapps/webapp1/foo/bar.page.get.py`         | Handles `GET /foo/bar`                             |
| `my_webapps/webapp1/foo/bar.page.post.py`        | Handles `POST /foo/bar`                            |
| `my_webapps/webapp1/foo/bar.page.default.py`     | Handles every other method for `/foo/bar`          |
| `my_webapps/webapp1/users/{user_id}.page.get.py` | Handles `GET /users/123`, and is passed `user_id`  |
| `my_webapps/webapp1/files.tree.get.py`           | Handles `GET /files` and every path beneath it     |
| `my_webapps/webapp1/foo.hook.early.py`           | Early hook: runs before every handler under `/foo` |
| `my_webapps/webapp1/foo.hook.late.py`            | Late hook: runs after every handler under `/foo`   |
| `my_webapps/webapp1.404.py`                      | Builds the response for any `404` on the site      |
| `my_webapps/webapp1/assets.tree.get.py`          | Serves the files under `/assets`, in one line      |

A file is sent only where a handler sends it, and Cylinder comes with that handler. This is the whole of
`assets.tree.get.py`:

```python
from cylinder import static_file as main
```

Nothing else in the tree is ever sent, so a database or a template that lands there by mistake is not
public.

Notice that there are no `index` files. A handler is named after the last part of the path it serves, so
the tabs in your editor read `payments.page.get.py` and `users.page.post.py`, not six copies of `index.py`.

A handler answers for its own path. A URL that nobody wrote a file for gets a `404`, with no code needed.
For a path with a dynamic part, a name in braces stands for any value: `{user_id}.page.get.py` answers
`/users/123` and is passed `user_id`, as described below.

## What a handler can ask for

A handler is a function named `main()`. It names the things it needs as parameters, in any order, and
Cylinder passes them in:

```python
def main(request, response, logger, abort):
    if "token" not in request.args:
        abort(401)
    logger.info("token accepted")
    response.data = "Welcome back"
    return response
```

| Parameter     | What it is                                                                       |
| ------------- | -------------------------------------------------------------------------------- |
| `request`     | The Werkzeug `Request` for this request                                          |
| `response`    | The Werkzeug `Response` to fill in and return                                    |
| `logger`      | A logger that tags every record with the request ID                              |
| `abort`       | Stops the request with an HTTP error or a redirect                               |
| a placeholder | The value it stood for: `"123"` when `{user_id}.page.get.py` serves `/users/123` |
| `remainder`   | The rest of the path: `["a", "b"]` when `files.tree.get.py` serves `/files/a/b`  |
| your own      | Anything you return from `app_map()`, such as a database or config               |

Sharing something with every handler takes one line in `app_map()`:

```python
def app_map(request):
    return "my_webapps", "webapp1", {"config": config, "render_template": render_template}
```

## Compared with other file-based routers

File-based routing is best known from JavaScript, in Next.js, SvelteKit, and Nuxt, and from PHP before
them. For Python it mostly comes as a plugin that adds a directory of routes to Flask, FastAPI, or Django.
Cylinder is a framework that is built on the idea, and it differs in these ways:

-   **There is no build step.** No route manifest is compiled and no code is generated. Cylinder reads the
    directory when a request arrives, so a file that you add is a URL on the next request.
-   **A file is named for the path and the method that it serves.** `payments.page.post.py` is the code for
    a `POST` to `/payments`, where Next.js has a `page.tsx` in every directory and SvelteKit a
    `+page.svelte`. A listing shows which methods a URL answers, and any other method gets a `405` with no
    code.
-   **Shared logic is layered, and a page cannot skip it.** A
    [hook](https://plasmacan.github.io/cylinder/hooks/) covers everything beneath it, and
    [every hook](https://plasmacan.github.io/cylinder/hooks/#every-hook-on-the-path-runs) between the site
    root and the URL runs. A login check at `/admin` cannot be switched off by a file deeper in the tree.
    Many routers have one middleware file for the whole application, and it has to match paths itself.
-   **An error page is a file in the tree too.** `webapp1.404.py` builds every `404` on the site, a file
    deeper in the tree
    [takes over for one section](https://plasmacan.github.io/cylinder/errors/#different-error-pages-for-different-sections),
    and any error status can have one.
-   **Static files follow the same rules as pages.** A file is sent only where a handler sends it, where
    PHP made every file under the web root public. The hooks above a file run before it is sent, so the
    login check that covers the pages of a section covers its downloads too.
-   **A file answers to one URL.** Cylinder looks each name up in a listing of its directory, and never
    asks the filesystem for it. So where the filesystem ignores letter case, as on Windows and macOS,
    `/ADMIN/report` does not reach a page past the hook that was written for `/admin`. Nothing is found
    through a symbolic link either.
-   **A handler file keeps nothing between requests.** It is run again for each request, so a variable at
    the top of one is never shared between two visitors.

## More in the documentation

The [full documentation](https://plasmacan.github.io/cylinder/) covers each of these with examples:

-   **[Routing](https://plasmacan.github.io/cylinder/routing/):**
    [method files](https://plasmacan.github.io/cylinder/routing/#http-method-routing),
    [static files](https://plasmacan.github.io/cylinder/static-files/), and
    [paths with dynamic parts](https://plasmacan.github.io/cylinder/routing/#dynamic-paths) such as
    `/users/123`
-   **[Hooks](https://plasmacan.github.io/cylinder/hooks/):** shared logic that runs before or after every
    handler in a directory
-   **[Error handling](https://plasmacan.github.io/cylinder/errors/):**
    [`abort()`](https://plasmacan.github.io/cylinder/errors/#abort),
    [redirects](https://plasmacan.github.io/cylinder/errors/#redirects), and
    [custom error pages](https://plasmacan.github.io/cylinder/errors/#error-handler-files) for part or all
    of a site
-   **[Composition](https://plasmacan.github.io/cylinder/composition/):**
    [Jinja2 templates](https://plasmacan.github.io/cylinder/composition/#html-templates-and-jinja2),
    [SQLAlchemy](https://plasmacan.github.io/cylinder/composition/#databases-and-sqlalchemy),
    [sessions](https://plasmacan.github.io/cylinder/composition/#sessions), and
    [configuration](https://plasmacan.github.io/cylinder/composition/#configuration-and-environments)
-   **[Operations](https://plasmacan.github.io/cylinder/operations/):**
    [testing](https://plasmacan.github.io/cylinder/testing/) with the built-in test client,
    [logging](https://plasmacan.github.io/cylinder/operations/#logging),
    [streaming](https://plasmacan.github.io/cylinder/operations/#streaming), and
    [thread safety](https://plasmacan.github.io/cylinder/operations/#thread-safety)

The documentation also has a [quickstart](https://plasmacan.github.io/cylinder/quickstart/), a guide to
[building a JSON API](https://plasmacan.github.io/cylinder/json-apis/), a guide to
[large applications](https://plasmacan.github.io/cylinder/large-applications/), a
[deployment guide](https://plasmacan.github.io/cylinder/deployment/), a
[reference](https://plasmacan.github.io/cylinder/reference/), a
[security checklist](https://plasmacan.github.io/cylinder/security/), a page on
[what Cylinder does not do](https://plasmacan.github.io/cylinder/limits/), and a
[skill file for AI coding assistants](https://plasmacan.github.io/cylinder/ai-assistants/).

## Contributing

Bug reports and pull requests are welcome. The
[contributing guide](https://plasmacan.github.io/cylinder/general/contributing/) explains how to set up the
tools and what CI checks, and the [design notes](https://plasmacan.github.io/cylinder/design/) say why the
code is written the way it is.

## License

Cylinder is released under the
[Apache License 2.0](https://github.com/plasmacan/cylinder/blob/main/LICENSE).

It is supported by [The Plasma Foundation Inc.](https://www.guidestar.org/profile/88-3345768), a 501(c)(3)
nonprofit founded by [Tier2 Technologies](http://tier2.tech/) to support software that benefits the world
at large.

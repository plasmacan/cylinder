# Routing

In Cylinder the directory tree is the routing table. This page explains how a request is matched to a file.
Once you know the rule, you can predict where any request will go by looking at a directory listing, and
you can find the code for any URL without searching.

## The shape of a webapp

A webapp is a directory, plus the files that sit beside it and share its name:

```text
my_webapps
    |-- webapp1.ex.get.py          handles GET /
    |-- /webapp1
        |-- about.ex.get.py        handles GET /about
        |-- /foo
            |-- bar.ex.get.py      handles GET /foo/bar
```

Every handler file is named in three parts:

| Part   | Example | Meaning                                                           |
| ------ | ------- | ----------------------------------------------------------------- |
| name   | `bar`   | The last segment of the URL path this file handles                |
| kind   | `.ex`   | A page handler. `.eh` and `.lh` are [hooks](hooks.md)             |
| method | `.get`  | The HTTP method, in lowercase, or `.default` for any other method |

The file that handles `/foo/bar` is named `bar` and lives in the `foo` directory. The file that handles the
root of the site is named after the webapp and lives beside the webapp's directory.

Matching is case-sensitive on every operating system. A directory named `API` matches `/API/...` and does
not match `/api/...`. That holds on Windows and macOS too, where the filesystem itself would open the
directory under either spelling, so a site answers the same URLs on a developer's machine as on a Linux
server.

## Why there are no index files

Many frameworks and file-based routers revolve around names like `index.html`, `index.php`, or `page.tsx`.
Cylinder intentionally does not.

In a large project, index-style names produce "index soup": you open several tabs in your editor and they
all have the same name, even though they are different pages. Cylinder names each handler after the last
segment of the path it serves, so the tabs read `payments.ex.get.py` and `company.ex.get.py`.

For example, the handlers on the way to `/API/v2/reports/company/payments` look like this:

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- /API
            |-- /v2
                |-- reports.ex.get.py
                |-- /reports
                    |-- company.ex.get.py
                    |-- /company
                        |-- payments.ex.get.py
```

A path segment can be both a file and a directory. `/API/v2/reports/company` is handled by
`company.ex.get.py`, and the pages beneath it live in the `company` directory next to that file.

## HTTP method routing

The method is part of the filename, so one URL can have a separate file for each method:

```text
        |-- /foo
            |-- bar.ex.get.py          handles GET /foo/bar
            |-- bar.ex.post.py         handles POST /foo/bar
            |-- bar.ex.default.py      handles PUT, DELETE, and anything else
```

-   `.get`, `.post`, `.put`, `.delete` and so on handle that one method.
-   `.default` handles any method that has no file of its own at that path.
-   Custom methods work too. `bar.ex.move.py` handles `MOVE /foo/bar`. Method names must be alphabetic, and
    `DEFAULT` is reserved. No file can be named for any other method, such as `M-SEARCH`, so a request that
    uses one [gets a `501`](#when-nothing-matches).

### HEAD requests

You do not need to write anything to support `HEAD`. A `HEAD` request is answered by the same files as a
`GET` to that URL: the `.get` page handler or the static file, along with the `.get` hooks. Werkzeug then
sends the status and headers and drops the body, so the response carries the same `Content-Length` and
other headers the `GET` would have.

If you want `HEAD` to behave differently, for example to skip expensive work that only matters for the
body, add a `.head` file. `bar.ex.head.py` takes over `HEAD /foo/bar` from `bar.ex.get.py`.

Your handler still sees the real method, so `request.method` is `"HEAD"` even when a `.get` file is
running.

## How requests are matched

Cylinder chooses the most specific file on disk:

1.  A deeper path wins over a shallower one.
2.  At the same path, an exact method match wins over `.default`.
3.  For a `HEAD` request at the same path, `.head` wins over `.get`, which wins over `.default`.
4.  A static file is served only when the URL matches its path exactly, for `GET` and `HEAD` requests.
5.  A page handler serves its own path. It serves the paths beneath it only if it asks for the
    [`remainder`](#dynamic-paths) parameter.

Given this layout, in which `foo.ex.default.py` asks for `remainder` and the other handlers do not:

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- foo.ex.default.py
        |-- /foo
            |-- bar.ex.get.py
            |-- bar.ex.post.py
            |-- bar.txt
```

requests are matched like this:

| Request              | Handled by                             |
| -------------------- | -------------------------------------- |
| `GET /`              | `webapp1.ex.get.py`                    |
| `GET /foo/bar`       | `bar.ex.get.py`                        |
| `POST /foo/bar`      | `bar.ex.post.py`                       |
| `HEAD /foo/bar`      | `bar.ex.get.py`, with the body dropped |
| `PUT /foo/bar`       | `foo.ex.default.py`                    |
| `GET /foo/bar/extra` | `foo.ex.default.py`                    |
| `GET /foo/bar.txt`   | the static file `bar.txt`              |
| `GET /anything-else` | no handler, so the response is `404`   |

`PUT /foo/bar` has no file of its own, so Cylinder walks up the tree to the nearest file that accepts the
method and serves the path, which is `foo.ex.default.py`.

`GET /foo/bar/extra` walks up in the same way. `bar.ex.get.py` does not ask for `remainder`, so for a path
beneath its own it is passed over as if it were not there. `GET /anything-else` walks all the way up: the
only handler above it is `webapp1.ex.get.py`, which does not ask for `remainder` either.

Rule 1 takes priority over rule 2. A deeper `.default` file is chosen over a shallower file with the exact
method.

### When nothing matches

If no page handler serves the request, the response depends on the method:

| Method           | Response              |
| ---------------- | --------------------- |
| `GET` and `HEAD` | `404 Not Found`       |
| any other method | `501 Not Implemented` |

A `GET` asks what is at a URL, and the answer is that nothing is. For any other method, Cylinder cannot
tell a URL that does not exist from one that does not accept that method, so it answers that nothing
implements the method there.

A method that no file can be named for is answered the same way. That is a method that is not alphabetic,
such as `M-SEARCH`, or the reserved `DEFAULT`. No page handler serves it, not even a `.default` one, so the
response is a `501`. The `.default` hooks run for it as they do for any request.

A site therefore needs no code to turn down a URL that nobody wrote a page for. The response is built like
any other error: the [early hooks](hooks.md) run first, then the
[error handler file](errors.md#error-handler-files) for `404` or `501`, then the late hooks.

## Dynamic paths

Not every URL has a file of its own. In a REST API you might expect:

-   `GET /API/v1/users` to list users
-   `GET /API/v1/users/123` to return one user
-   `PUT /API/v1/users/123` to update one user

Cylinder does not use route patterns such as `/users/<id>`. A handler that asks for the `remainder`
parameter serves the paths beneath its own as well, and receives whatever is left of the path:

```text
        |-- /API
            |-- /v1
                |-- users.ex.get.py
                |-- users.ex.put.py
```

With `remainder` in its signature, `users.ex.get.py` handles both `GET /API/v1/users` and
`GET /API/v1/users/123`.

### Accessing the remaining path

`remainder` is a list of the URL path segments that come after the part of the path the handler's file
matched.

| Request                        | `remainder`         |
| ------------------------------ | ------------------- |
| `GET /API/v1/users`            | `[]`                |
| `GET /API/v1/users/123`        | `["123"]`           |
| `GET /API/v1/users/123/orders` | `["123", "orders"]` |

The handler decides which of those shapes are valid:

```python
def main(response, remainder, abort):
    if not remainder:
        response.data = "list users"
    elif len(remainder) == 1:
        user_id = remainder[0]
        response.data = f"get user {user_id}"
    else:
        abort(404)

    return response
```

Because `remainder` is relative to the handler's own file, this code does not depend on how deep the file
sits in the tree. It keeps working unchanged if you move `users.ex.get.py` to `/API/v2/`.

### Paths a handler does not serve

A handler that does not ask for `remainder` serves its own path and nothing beneath it:

```python
def main(response):
    response.data = "Hello Bar!"
    return response
```

As `bar.ex.get.py`, this answers `GET /foo/bar`. For `GET /foo/bar/extra` Cylinder passes it over and looks
further up the tree for a handler that does ask for `remainder`. If there is none, the response is a
[`404`](#when-nothing-matches).

A handler that asks for `remainder` has taken on every path beneath it that has no closer match. It should
turn down the ones it does not serve, as the example above does with `abort(404)`.

What counts is the signature, not what the handler does with the value. A handler can ask for `remainder`
only to answer for a whole section of the site:

```python
# old-shop.ex.get.py
def main(remainder, abort):
    abort(301, "/store")
```

A few details about `remainder`:

-   Empty, `.` and `..` segments are dropped, so `/API/v1/users//123/` also gives `["123"]`.
-   When a static file is served, `remainder` is `[]`.
-   Hooks and error handlers receive the same `remainder` as the page handler for the request, not one
    relative to their own file. Asking for it there has no effect on routing: a hook or an error handler
    always covers the paths beneath it.
-   If no page handler serves the request, `remainder` holds every segment of the path.
-   It counts as asked for when it is an ordinary parameter of `main()`, with or without a default value.
    Cylinder never passes a keyword-only parameter, so one of those does not count.
-   To see whether a handler asks, Cylinder loads its file. A handler that is passed over is not called,
    but the code at [the top of its file](handlers.md#what-belongs-at-the-top-of-a-handler-file) runs.
-   The full path is still available as `request.path`, and the query string as `request.args`.

### Keep URLs flat

A dynamic segment ends the part of a URL that the tree can route. No directory stands for "any value", so
nothing can be placed beneath `/users/123`. For `/users/123/posts/456`, the handler for `/users` receives
`["123", "posts", "456"]` and has to take it apart itself.

So do not nest one resource under another. Give each kind of resource a path of its own, with its ID as the
only dynamic segment, and say how resources are related in the query string:

| Instead of                      | Use                  |
| ------------------------------- | -------------------- |
| `/users/123/posts`              | `/posts?user=123`    |
| `/users/123/posts/456`          | `/posts/456`         |
| `/users/123/posts/456/comments` | `/comments?post=456` |

```text
        |-- /API
            |-- /v1
                |-- comments.ex.get.py
                |-- posts.ex.get.py
                |-- users.ex.get.py
```

`posts.ex.get.py` returns one post by its ID, or lists the posts that the query string asks for:

```python
import json

def main(request, remainder, abort, posts):
    if not remainder:
        user = request.args.get("user")
        return json.dumps([post for post in posts.values() if not user or post["user"] == user])

    if len(remainder) > 1 or remainder[0] not in posts:
        abort(404)

    return json.dumps(posts[remainder[0]])
```

Here `posts` is an [extra parameter](composition.md#extra-parameters-on-main) that stands in for a
database.

Flat URLs are the better shape for an API on any framework, not a way around a limit:

-   **They are easier to keep in your head.** Each kind of resource is in one place, and the code for
    `/posts/456` is in `posts.ex.get.py`, at a path you can work out.
-   **They are easier to call.** A program that holds the ID of a post builds the URL from that one value.
    It does not have to know which user the post belongs to, or carry that around.
-   **Filters combine.** `/posts?user=123&tag=python` needs no new path. A nested URL can name one parent.

This relies on an ID that identifies a resource without its parent, as a database key does. Whether a
visitor may see a post is decided from the post and the visitor, in either shape: a parent in the URL is
not a permission check.

If a nested URL has to exist, for example to match an API that is already published, the handler above the
first dynamic segment asks for `remainder` and checks each shape it serves, as in
[Accessing the remaining path](#accessing-the-remaining-path).

## Static files

A webapp's tree holds two kinds of file, and the name of a file says which it is:

-   **A Python file is code.** A handler runs when a request matches it. No Python file is ever sent to a
    client.
-   **Any other file is content.** It is served as it is, at the URL that matches its path.

This is the model PHP made familiar, where the `.php` files in a site's directory run and every other file
is there to be downloaded. There is no static directory to configure and no URL prefix to remember. A
stylesheet or an image goes where its URL says it is, which can be right beside the page that uses it:

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- logo.png
        |-- /css
            |-- site.css
```

`GET /logo.png` returns the image and `GET /css/site.css` returns the stylesheet. The `Content-Type` comes
from the file extension, using Python's standard
[`mimetypes`](https://docs.python.org/3/library/mimetypes.html) module. A `HEAD` request returns the same
headers without reading the file.

Static files pass through [hooks](hooks.md) like any other response, so a late hook can add caching or
security headers to them.

### Caching and partial downloads

Cylinder sends an `ETag` and a `Last-Modified` header with every static file, and answers the requests that
browsers and download tools build from them:

| The client sends                       | Cylinder answers                                          |
| -------------------------------------- | --------------------------------------------------------- |
| `If-None-Match` or `If-Modified-Since` | `304 Not Modified` with no body, if the file is unchanged |
| `Range: bytes=...`                     | `206 Partial Content` with just that part of the file     |
| A range that starts past the end       | `416 Range Not Satisfiable`                               |

So a browser that already has a file downloads it again only when it has changed, a video can be seeked,
and an interrupted download can resume.

Static files are sent with `Cache-Control: no-cache`. Despite the name, that allows caching: it tells the
browser to check with the server before reusing its copy. The check costs one small `304` response, and it
means an edited file is never shown stale.

Cylinder tells whether a file has changed by its modification time and its size, as most web servers do. A
file that is replaced by one with the same size and the same modification time looks unchanged, and
browsers keep the copy they have. That can happen when a build gives every file a fixed time, as some
container image builds do. If yours does, put a version or a hash of the content in the file's name, so
that a changed file has a new URL.

For files that never change at a given URL, such as assets with a version in their name, a late hook can
tell browsers to stop checking:

```python
# assets.lh.get.py
def main(response):
    # a late hook also runs on errors and redirects, which must not be kept for a year
    if response.status_code in (200, 206, 304):
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response
```

The check on the status matters. A late hook runs on every response under its directory, so without it the
error for an asset that is not deployed yet, or a redirect to a login page, would be stored for a year too.

### What a late hook sees for a static file

Cylinder chooses the answer to a static file request when it serves the file, before the late hook runs.
When a file is served, the hook sees one of four statuses:

| Status | When                                              |
| ------ | ------------------------------------------------- |
| `200`  | The whole file is sent                            |
| `206`  | Part of the file is sent, for a `Range` request   |
| `304`  | The client's copy is current, and no body is sent |
| `416`  | The `Range` asked for starts past the end         |

A hook that should apply whenever the file is the answer needs to accept `200`, `206`, and `304`. One that
checks for `200` alone stops applying once browsers have the file and start receiving `304`.

Because the choice is already made, a late hook can change the headers of a `304`, but changing the `ETag`
or `Last-Modified` there does not change which of the four was chosen.

### Pre-compressed assets

A file with a compression suffix is described as what is inside it, with the compression as its
`Content-Encoding`:

| File            | `Content-Type`      | `Content-Encoding` |
| --------------- | ------------------- | ------------------ |
| `script.js.br`  | `text/javascript`   | `br`               |
| `site.css.gz`   | `text/css`          | `gzip`             |
| `backup.tar.gz` | `application/x-tar` | `gzip`             |

A browser decompresses such a response before using it. That lets you compress an asset once, ahead of
time, and link to the compressed copy directly:

```html
<script src="/script.js.br"></script>
```

Every current browser accepts gzip, and accepts Brotli over HTTPS. Cylinder sends the file whether or not
the client says it accepts the encoding, so link to a compressed copy only where you know it will be
understood.

### Compressed downloads

The same rule applies to a compressed file that is meant to be downloaded, where it is not what you want. A
browser that downloads `/backup.tar.gz` removes the gzip layer in transit and saves a plain tar archive
under a name that still ends in `.tar.gz`.

To serve compressed files as they are stored, keep them in their own directory and add a late hook beside
it that describes them as plain gzip files:

```text
        |-- downloads.lh.get.py
        |-- /downloads
            |-- backup.tar.gz
```

`downloads.lh.get.py`:

```python
def main(request, response):
    if request.path.endswith(".gz") and response.status_code in (200, 206, 304):
        response.content_type = "application/gzip"
        del response.headers["Content-Encoding"]
    return response
```

The file is still served as a static file, so conditional requests and resumable downloads keep working.
The hook is named `.get`, which also covers `HEAD`. It checks the status so that the error page for a
download that does not exist is not described as a gzip file.

### What is never served

Two kinds of file in the tree are not content, and Cylinder never sends them:

-   **Python files.** Any file whose name contains `.py`, in any letter case. That covers `.py`, `.pyc`,
    and `.pyz` files, as well as leftover copies of source such as `handler.py~`, `handler.py.bak`, and
    `handler.py.orig`.
-   **Hidden files.** Any path with a segment that starts with a dot, such as `/.env` or `/.git/config`.

A request for one of them is treated as if the file were not there, so it goes on to the normal handler
matching.

Every other file in the tree is content, and anyone can ask for it. A file that is neither code nor content
for visitors, such as a template, a database, or a configuration file, goes beside the webapp directory and
not inside it. [Composing an application](composition.md) shows the layouts, and [Security](security.md)
lists what to check before deploying.

## Several sites from one process

`app_map()` runs for every request and chooses the webapp, so one process can serve several sites:

```python
SITES = {
    "foo.com": "foo",
    "bar.com": "bar",
}

def app_map(request):
    return "my_webapps", SITES.get(request.host, "bar")
```

This plays a role similar to Apache virtual hosts or nginx server blocks, expressed in Python. Look the
hostname up in a fixed table as shown, and do not pass a value from the request straight through as the
webapp name.

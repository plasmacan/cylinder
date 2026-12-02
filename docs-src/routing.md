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

A page handler can also be of the kind `.tree`, which serves the [paths beneath it](#dynamic-paths) as
well, and a name can be a [placeholder](#placeholders) such as `{user_id}`, which stands for any value.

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
5.  An `.ex.` page handler serves its own path only. A [`.tree.`](#handlers-for-a-whole-tree) page handler
    also serves the paths beneath it. At the same path and for the same method, `.ex.` wins over `.tree.`
6.  A name wins over a [placeholder](#placeholders): a segment is taken as a value only when nothing in the
    directory is named for it.
7.  A URL is served in [one spelling](#one-spelling-for-each-url) only.

Given this layout:

```text
my_webapps
    |-- webapp1.ex.get.py
    |-- /webapp1
        |-- foo.tree.default.py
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
| `PUT /foo/bar`       | `foo.tree.default.py`                  |
| `GET /foo/bar/extra` | `foo.tree.default.py`                  |
| `GET /foo/bar.txt`   | the static file `bar.txt`              |
| `GET /anything-else` | no handler, so the response is `404`   |

`PUT /foo/bar` has no file of its own, so Cylinder walks up the tree to the nearest `.tree.` file that
accepts the method, which is `foo.tree.default.py`.

`GET /foo/bar/extra` walks up in the same way. `bar.ex.get.py` is an `.ex.` file, so for a path beneath its
own it is passed over as if it were not there. `GET /anything-else` walks all the way up: the only handler
above it is `webapp1.ex.get.py`, which serves `/` and nothing else.

Rule 1 takes priority over rule 2. A deeper `.default` file is chosen over a shallower file with the exact
method.

### When nothing matches

If no page handler serves the request, the response says what is at the URL:

| The URL                                        | Response                                         |
| ---------------------------------------------- | ------------------------------------------------ |
| has no page and no static file, for any method | `404 Not Found`                                  |
| has one, but not for the method of the request | `405 Method Not Allowed`, with an `Allow` header |

The `Allow` header lists the methods that have a file: those of the page handlers at the URL and of the
`.tree.` handlers above it, with `HEAD` wherever `GET` is, and `GET` and `HEAD` for a static file. With
`users.ex.get.py` and `users.ex.post.py`, a `DELETE /users` gets `Allow: GET, HEAD, POST`. A `GET` is
answered the same way: where a URL has only a `.post` file, it gets a `405`.

A method that no file can be named for gets `501 Not Implemented` at every URL. That is a method that is
not alphabetic, such as `M-SEARCH`, or the reserved `DEFAULT`. No page handler serves it, not even a
`.default` one. The `.default` hooks run for it as they do for any request.

A site therefore needs no code to turn down a URL that nobody wrote a page for, or a method that a URL has
no file for. The response is built like any other error: the [early hooks](hooks.md) run first, then the
[error handler file](errors.md#error-handler-files) for the status, then the late hooks.

### One spelling for each URL

A page is served at one URL, and not at the others that resemble it. Each of these is answered as a URL
that no page serves:

| Request      | Why it is not `/foo/bar` |
| ------------ | ------------------------ |
| `/foo/bar/`  | A slash at the end       |
| `/foo//bar`  | A slash too many         |
| `/foo/./bar` | A `.` or a `..` segment  |
| `/foo\bar`   | A backslash              |

So a page has one address for links, caches, and search engines, and a rule in a proxy that names `/admin`
sees the same path that Cylinder serves. The hooks on the way to the page still run for such a request, so
a hook that asks for a login answers before the `404` does.

To send a visitor who adds a slash on to the page instead, add
[a hook that redirects](hooks.md#example-redirecting-a-stray-slash).

## Dynamic paths

Not every URL has a file of its own. In a REST API you might expect:

-   `GET /API/v1/users` to list users
-   `GET /API/v1/users/123` to return one user
-   `GET /API/v1/users/123/posts` to list that user's posts

Cylinder has no route patterns in code. The dynamic part of a route goes in a filename, like every other
part of it, in one of two ways:

-   A [placeholder](#placeholders) such as `{user_id}` is a name that stands for any one segment.
-   A [`.tree.` handler](#handlers-for-a-whole-tree) serves its own path and every path beneath it.

Reach for a placeholder first: it fits whenever you know the shape of the URL. A `.tree.` handler is for a
path of any depth, or for a whole section that gets one answer.

### Placeholders

A file or directory named with a parameter name in braces matches any one segment of a URL:

```text
        |-- /API
            |-- /v1
                |-- users.ex.get.py              handles GET /API/v1/users
                |-- /users
                    |-- {user_id}.ex.get.py      handles GET /API/v1/users/123
                    |-- /{user_id}
                        |-- posts.ex.get.py      handles GET /API/v1/users/123/posts
```

The segment is passed in as the parameter that the placeholder names:

```python
# {user_id}.ex.get.py
def main(response, user_id):
    response.data = f"get user {user_id}"
    return response
```

The path on disk is the URL with names where the values go. It is also how an OpenAPI document writes the
same route: `/API/v1/users/{user_id}/posts`.

A placeholder stands for exactly one segment. Nothing in this layout serves `/API/v1/users/123/extra`, so
it is a [`404`](#when-nothing-matches) without any code.

The value is a string, as the client sent it. Cylinder does not convert or check it, so `user_id` can be
`123`, `abc`, or a thousand characters long. The handler decides what is valid.

Everything else about a file works as it does under an ordinary name. `{user_id}.ex.put.py` handles another
method, `{user_id}.404.py` is an error handler, and `{user_id}.eh.default.py` is a hook for
`/API/v1/users/123` and everything beneath it. Hooks, error handlers, and the handlers beneath a
placeholder can all ask for its value.

A placeholder can be a directory, as `{user_id}` is above, so one resource can sit beneath another.
[Nested resources](json-apis.md#nested-resources) builds an example, and says when a flat URL is the better
choice.

Five rules keep a placeholder predictable:

-   **A name of its own wins.** If anything in the directory is named for the segment, the segment is that
    name and not a value. With `me.ex.get.py` beside `{user_id}.ex.get.py`, `/users/me` goes to
    `me.ex.get.py`. A hook, an error handler, a directory, or a static file under its full name counts as
    much as a page handler does.
-   **Cylinder does not go back.** Once a segment has matched a name of its own, the placeholder plays no
    part in the request. If `me` is also a directory, `/users/me/posts` is looked for in that directory
    only.
-   **One placeholder to a directory.** `{user_id}.ex.get.py` and the directory `{user_id}` belong
    together. With a second placeholder of another name beside them, a request that needs one gets a `500`,
    and the log names both.
-   **A placeholder cannot take the name of another parameter.** That covers the built-in parameters, the
    ones from `app_map()`, and a placeholder higher up the same path. A request that reaches one gets a
    `500`.
-   **The name is a Python identifier.** Braces around anything else, such as `{user-id}`, make an ordinary
    name that matches only itself.

### Handlers for a whole tree

A page handler of the kind `.tree` serves its own path and every path beneath it that has no closer match.
It is named like any other page handler, with `.tree` where `.ex` would be:

```text
        |-- files.tree.get.py        handles GET /files, /files/2024, /files/2024/q3.pdf, ...
        |-- old-shop.tree.get.py     handles GET /old-shop and everything beneath it
```

Such a handler can answer for a whole section without looking at the path:

```python
# old-shop.tree.get.py
def main(abort):
    abort(301, "/store")
```

### Accessing the remaining path

`remainder` is a list of the URL path segments that come after the part of the path the handler's file
matched. A `.tree.` handler uses it to see which of its paths was asked for:

| Request                  | `remainder` in `files.tree.get.py` |
| ------------------------ | ---------------------------------- |
| `GET /files`             | `[]`                               |
| `GET /files/2024`        | `["2024"]`                         |
| `GET /files/2024/q3.pdf` | `["2024", "q3.pdf"]`               |

The handler decides which of those shapes are valid:

```python
def main(response, remainder, abort):
    if len(remainder) > 2:
        abort(404)
    response.data = "files in /" + "/".join(remainder)
    return response
```

`remainder` is relative to the handler's own file, so this code keeps working unchanged if you move
`files.tree.get.py` to another directory. A few more details:

-   Any handler, hook, or error handler can ask for `remainder`. Asking has no effect on routing.
-   For an `.ex.` handler and for a static file it is `[]`.
-   Hooks and error handlers receive the same `remainder` as the page handler for the request, not one
    relative to their own file.
-   If no page handler serves the request, `remainder` holds every segment of the path.
-   The full path is still available as `request.path`, and the query string as `request.args`.

### Paths a handler does not serve

An `.ex.` handler serves its own path and nothing beneath it. As `bar.ex.get.py`, a handler answers
`GET /foo/bar`. For `GET /foo/bar/extra` Cylinder passes it over and looks further up the tree for a
`.tree.` handler. If there is none, the response is a [`404`](#when-nothing-matches).

What a handler serves is decided by its filename alone. The parameters it asks for never change it.

A `.tree.` handler has taken on every path beneath it that has no closer match. It should turn down the
ones it does not serve, as the example above does with `abort(404)`. Otherwise it answers `200` for URLs
that do not exist.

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

Three kinds of file in the tree are not content, and Cylinder never sends them:

-   **Python files.** Any file whose name contains `.py`, in any letter case. That covers `.py`, `.pyc`,
    and `.pyz` files, as well as leftover copies of source such as `handler.py~`, `handler.py.bak`, and
    `handler.py.orig`.
-   **Hidden files.** Any path with a segment that starts with a dot, such as `/.env` or `/.git/config`.
-   **Links.** A symbolic link, or a junction on Windows, and everything reached through one. A link is
    passed over as code too: a handler or a hook that is a link does not run.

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

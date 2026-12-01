# Changelog

What changed in each release. Entries under a **Changed** heading can affect an existing app when you
upgrade.

## 0.3.3

### Fixed in 0.3.3

-   **An error or redirect no longer carries the `ETag` of the response it replaced.** When a request was
    aborted after an `ETag` had been set, most often by a late hook that refused a static file, the error
    response kept the `ETag` and `Accept-Ranges` headers of the file. A browser could store the error page
    under the file's `ETag`, and later be told that the page was still current. Both headers are now
    dropped, as `Location` already was. See [What survives an abort](errors.md#what-survives-an-abort).

### Documentation in 0.3.3

-   **The late hook examples in Routing no longer apply to errors.** The example that gives assets a long
    `Cache-Control` set it on every response, so an error or a redirect under that directory was stored for
    a year too. The example for compressed downloads described the error page for a missing file as a gzip
    file. Both now check the status. If you copied either one, add the check. See
    [Caching and partial downloads](routing.md#caching-and-partial-downloads).
-   Routing explains
    [what a late hook sees for a static file](routing.md#what-a-late-hook-sees-for-a-static-file): the four
    statuses, and that the answer is chosen before the hook runs.
-   Conditional and range requests for static files are now listed under **Changed** in 0.3.0, not
    **Added**, because they changed which responses a late hook sees.
-   Routing explains
    [how Cylinder tells that a static file has changed](routing.md#caching-and-partial-downloads), and when
    a changed file can look unchanged.
-   The package summary shown on PyPI was missing a word.

## 0.3.2

### Fixed in 0.3.2

-   **Request IDs no longer repeat.** A generated request ID was made from the time the request arrived, so
    requests that started in the same instant, in different threads or worker processes, were given the
    same ID and their log records could not be told apart. The ID is now random. It keeps its form, `req_`
    followed by 13 hexadecimal digits. See [Request IDs](operations.md#request-ids).

-   **An edit is no longer missed when it keeps a handler file's length.** If a handler file was saved
    twice within one second and the second save left its length unchanged, such as changing a `1` to a `2`,
    Cylinder kept running the first version. It now runs the second. See
    [Reloading and restarts](operations.md#reloading-and-restarts).

### Improved in 0.3.2

-   **Requests are faster.** Cylinder compiles a handler file only when the file changes, and still runs it
    for every request. In a benchmark of small pages, a request took 21% to 26% less time on Linux and 30%
    to 39% less on Windows. Cylinder no longer writes `__pycache__` directories beside handler files.

## 0.3.1

### Fixed in 0.3.1

-   **A failing `500` handler runs once.** A `500` error handler that raised an exception, or called
    `abort(500)`, was run a second time to answer for its own failure, so anything it did before failing,
    such as sending an alert, happened twice. The client still gets a plain `500`, and the traceback is
    still logged. See [Cylinder always answers](errors.md#cylinder-always-answers).

### Documentation in 0.3.1

-   Operations explains how to
    [restart automatically during development](operations.md#restarting-automatically-during-development)
    when an imported module changes, using Werkzeug's reloading server.

## 0.3.0

### Changed in 0.3.0

-   **Conditional and range requests for static files.** Static files are sent with `ETag`,
    `Last-Modified`, and `Accept-Ranges` headers. A client that already has the file gets a `304`, and a
    `Range` request gets a `206` with that part of the file. A late hook on static files therefore sees
    `304`, `206`, and `416` responses as well as `200`, so a hook that checks for `200` alone no longer
    applies to all of them. See
    [What a late hook sees for a static file](routing.md#what-a-late-hook-sees-for-a-static-file).

-   **Headers and cookies survive `abort()`.** When a request ends in `abort()`, a redirect, or an uncaught
    exception, the headers and cookies already set on the response are now kept on the error or redirect
    response. They used to be dropped. Headers that describe the discarded body, such as `Content-Type`,
    and a `Location` header are not kept, and a header the error sets itself is not overridden. If a
    handler sets a success-only header such as `Cache-Control: public` and then aborts, that header is now
    sent with the error. See [What survives an abort](errors.md#what-survives-an-abort).

-   **No `Content-Encoding: identity`.** Static files that are not compressed no longer carry this header.
    Compressed files are served as before, with their compression as the `Content-Encoding`.

-   **Static files are sent with `Cache-Control: no-cache`,** so browsers check with the server before
    reusing a cached copy. They used to be sent with no caching headers at all. A late hook can override
    it.

### Fixed in 0.3.0

-   **Exceptions no longer escape to the WSGI server.** Three cases used to: a late hook that raised after
    an `abort()` or a redirect, an error handler that called `abort()` with a status other than `500`, and
    an exception in `app_map()`. Cylinder now answers all of them itself and logs the cause. As a result,
    `abort()` can be used in an error handler and in `app_map()`, and cleanup registered in `app_map()`
    runs even if it raises afterwards. See [Cylinder always answers](errors.md#cylinder-always-answers).
-   **Drive letters in a URL on Windows.** A path segment such as `D:foo` caused a `500`, and a segment
    such as `C:foo` was treated as `foo`. Both are now ordinary segments on every operating system.

### Documentation in 0.3.0

-   The documentation is reorganized into separate pages, with new pages for JSON APIs, security, and a
    reference.
-   A [skill file for AI coding assistants](ai-assistants.md) is published with the documentation.
-   A new page covers [large applications](large-applications.md): why the model scales, how to lay out a
    big project, and the limits.
-   Operations explains how to [run under an ASGI server](operations.md#running-under-an-asgi-server),
    alone or beside async code.

## 0.2.3

### Added in 0.2.3

-   **`remainder` parameter.** Handlers can ask for the URL path segments left over after their file was
    matched, so they no longer need to count segments of `request.path`. See
    [Accessing the remaining path](routing.md#accessing-the-remaining-path).
-   **`HEAD` requests work without code.** A `HEAD` request runs the `.get` files and the body is dropped.
    A `.head` file still takes precedence. See [HEAD requests](routing.md#head-requests).
-   **Returning a string.** A handler can return a `str` or `bytes`, which becomes the response body. See
    [Returning a string as a shorthand](handlers.md#returning-a-string-as-a-shorthand).
-   **Default values for parameters.** A handler parameter with a default value keeps its default when
    Cylinder has nothing to pass for it.

### Changed in 0.2.3

-   **Unknown parameters are an error.** A handler, hook, or `app_map()` that asks for a parameter Cylinder
    cannot supply now raises `TypeError`. It used to receive `None`. Give the parameter a default value if
    it is optional.
-   **`HEAD` routing.** At a path with both a `.get` and a `.default` file, `HEAD` now runs the `.get`
    file. It used to run `.default`. `.get` hooks now run for `HEAD` requests as well.
-   **Static files.** Paths with a segment that starts with a dot, and files whose names contain `.py` in
    any letter case, are no longer served. See [What is never served](routing.md#what-is-never-served).
-   **`e` is always available.** It is `None` when no exception has been raised. It used to be available
    only after an exception.
-   **The error for a wrong return value** has new wording and reports the type that was returned.
-   **A built-in parameter named `remainder`** now takes precedence over an extra parameter of the same
    name from `app_map()`.
-   **Requires Python 3.10 or newer.** The package metadata now says so. Earlier versions were never able
    to run it.
-   **License metadata corrected** to Apache-2.0, matching the license file.

### Fixed in 0.2.3

-   **Cleanup callbacks.** Functions registered with `response.call_on_close()` were not called when a
    request ended in `abort()`, a redirect, or an uncaught exception. They now run however the request
    ends.
-   **Decorated handlers.** A `main()` wrapped by a decorator that uses `functools.wraps` now receives its
    parameters.
-   **Webapp directory.** A `site_dir` that contains `..`, is reached through a symbolic link, or differs
    in letter case from the working directory no longer causes every request to return `501`.
-   **`.` path segments** in a URL are now ignored, as `..` and empty segments already were.

## 0.2.2

-   Static files are read and sent in chunks, so a large file is no longer loaded into memory.

## Earlier releases

See the [releases page](https://github.com/plasmacan/cylinder/releases) on GitHub.

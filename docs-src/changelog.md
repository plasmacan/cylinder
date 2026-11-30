# Changelog

What changed in each release. Entries under a **Changed** heading can affect an existing app when you
upgrade.

## Unreleased

### Added since 0.2.3

-   **Conditional and range requests for static files.** Static files are sent with `ETag`,
    `Last-Modified`, and `Accept-Ranges` headers. A client that already has the file gets a `304`, and a
    `Range` request gets a `206` with that part of the file. See
    [Caching and partial downloads](routing.md#caching-and-partial-downloads).

### Changed since 0.2.3

-   **Headers and cookies survive `abort()`.** When a request ends in `abort()`, a redirect, or an uncaught
    exception, the headers and cookies already set on the response are now kept on the error or redirect
    response. They used to be dropped. Headers that describe the discarded body, such as `Content-Type`,
    are not kept, and a header the error sets itself is not overridden. If a handler sets a success-only
    header such as `Cache-Control: public` and then aborts, that header is now sent with the error. See
    [What survives an abort](errors.md#what-survives-an-abort).

-   **Compressed static files.** A file such as `backup.tar.gz` is now served as `application/gzip` with no
    `Content-Encoding` header. It used to be served as `application/x-tar` with `Content-Encoding: gzip`,
    which made browsers decompress it and save a file whose contents did not match its name. A `.txt.gz`
    file is therefore downloaded as a gzip file where it used to be displayed as text. Static files no
    longer carry `Content-Encoding: identity` either.

-   **Static files are sent with `Cache-Control: no-cache`,** so browsers check with the server before
    reusing a cached copy. They used to be sent with no caching headers at all. A late hook can override
    it.

### Fixed since 0.2.3

-   **Drive letters in a URL on Windows.** A path segment such as `D:foo` caused a `500`, and a segment
    such as `C:foo` was treated as `foo`. Both are now ordinary segments on every operating system.

### Documentation since 0.2.3

-   The documentation is reorganized into separate pages, with new pages for JSON APIs, security, and a
    reference.
-   A [skill file for AI coding assistants](ai-assistants.md) is published with the documentation.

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

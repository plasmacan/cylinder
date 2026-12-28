# Changelog

What each release changes for an app that already runs, and what to do about it. Older releases that asked
nothing of an app are left out. From 1.0, a change to [what is promised](reference.md#what-is-promised)
comes only with a new major number. A minor release can still fix what was wrong, and its entry here says
what that asks of an app.

## Unreleased

-   **`python -m cylinder_cli` runs the command.** It printed nothing and exited with `0`, whatever was
    wrong in the app.

## 1.3.0

-   **New: `cylinder check` reads the code of an app too**, and finds mistakes such as a name that nothing
    defines or that a module of Python does not have, a call with the wrong arguments, an `int()` of what a
    client sends with nothing to take its error, a request's value in an SQL statement, an `except` that
    takes what `abort()` raises, a call of another server with no timeout, and a `breakpoint()`.
    [What it catches](cli.md#what-it-catches) has them all. An app that keeps values of its own on
    `request` or `response` works as before and gets a warning for them: move them to
    [`g`](composition.md#the-g-object), or leave out the code with `--ignore attribute`. What is always a
    `500` is an error, so a build that runs `cylinder check` can fail after the upgrade for a mistake that
    was there before.
-   **New: `cylinder check` reads the modules of an app**, those that its script and its handlers import.
    It looks in them for the same mistakes, and for a name or an argument that a module does not take.
-   **New: `cylinder --version`.**
-   **`cylinder check` gives one warning for code that is never reached**, such as what comes after a
    `return`, and judges it no further. It gave errors there for pages that work.

## 1.2.1

-   **New: a pre-commit hook for `cylinder check`.** A project names Cylinder's repository and the hook
    `cylinder-check` in its `.pre-commit-config.yaml`, and pre-commit installs the command itself: see
    [On every change](cli.md#on-every-change). It asks nothing of an app.

## 1.2.0

-   **New: the `cylinder` command.** `cylinder explain` prints the files that answer a request, and
    `cylinder check` what is wrong in an app, from its source alone. It asks nothing of an app: see
    [The cylinder command](cli.md).

## 1.1.0

-   **New: async handlers and ASGI.** A handler, a hook, an error handler, or `app_map()` can be an
    `async def`, and `get_asgi_app()` serves a site under an ASGI server. Most sites need neither: see
    [Async and ASGI](async.md).
-   **A response that cannot be sent is a `500` under every server**: a control character in a header or in
    the status, a header name that is not a token, such as one with a space, a status that is not from
    `200` to `599`, a `Content-Length` that is not one number, or a header that only a server may send,
    such as `Connection`. Some servers sent it as it was, and Gunicorn dropped a header such as
    `Connection: close` without a word, so a site under Gunicorn that sets one now gets a `500`. Correct
    the code that sets it.
-   **A `StopIteration` that a file lets out is a `RuntimeError` in `e.original_exception`**, with the
    `StopIteration` as its `__cause__`. The request is a `500`, as it was. Change a `500` handler that
    looks for the `StopIteration`.

## 1.0.0

-   **Python 3.11 or newer, and a Werkzeug older than 3.2.** Upgrade Python first.
-   **The options of `get_app()` are passed by name.** Write `get_app(app_map, log_level=logging.INFO)`.
-   **What `app_map()` returns is checked.** Return `(site_dir, site_name)` or
    `(site_dir, site_name, extras)`, where `extras` is a dictionary or `None`. Anything else is a `500`.
-   **`site_name` is one name in `site_dir`, and not a path.** Move the directories on the way to the
    webapp into `site_dir`. A `site_dir` that is not a directory, or a `site_name` that names nothing in
    it, is a `500`: make `site_dir`
    [absolute](deployment.md#find-the-webapps-without-relying-on-the-working-directory).
-   **An extra cannot have the name of a parameter that Cylinder passes**, such as `logger`, `abort`, or
    the new `request_id`. Rename the extra.
-   **A redirect needs a URL, as a `str`.** `abort(302)` without one is a `500`, and so is one that is
    `None`, empty, or `bytes`.
-   **The argument after the status of an error is its description**, for a `405` and a `416` too. Pass
    anything else by name: `abort(405, "Only POST", valid_methods=["POST"])`.
-   **`abort(response)` runs no error handler.** To send the site's error page, abort with the status.
-   **`str(e)` of a redirect is `302 Found: /login`**, where it was `302 HTTPRedirect: /login`. Change code
    that compares the text.
-   **A log handler keeps its own formatter.** To change the format, give the handler a formatter.
    `caplog.text` is in pytest's format, so a test that matches it should match the record's message.
-   **A Python file beneath a file server is sent, unless it is a handler file.** Move source that must
    stay private out of the directories that `static_file` serves.
-   **`static_file` takes the `Content-Type` from Python's own table.** Before Python 3.14 a font is
    `application/octet-stream`. Set another type [in a handler](static-files.md#changing-what-is-sent)
    where a client needs it.
-   **The URL and the method in the log are ASCII, percent-encoded**: `/é` is logged as `/%C3%A9`. Change
    anything that searches the log for a URL.
-   **`from cylinder import *` imports `get_app` and `static_file` only.** Import any other name by itself.
-   **`app.abort`, `app.global_proxy`, and the module's `__author__` and the like are gone.** Use the
    `abort` that a handler is passed, and `importlib.metadata` for the package's details.
-   **`cylinder.__version__` has no `v`**: it is `"1.0.0"`.

## 0.8.0

-   **An error handler or a late hook that reads the body opts in.** Set `request.shallow = False` before
    the line that reads it: see
    [Only a page handler reads the request body](handlers.md#only-a-page-handler-reads-the-request-body).
-   **Cylinder logs every uncaught exception.** Take the logging of the traceback out of a `500` handler,
    or it is logged twice.
-   **Two examples in the guide were wrong.** If you copied
    [the hook that redirects a stray slash](hooks.md#example-redirecting-a-stray-slash), copy it again: it
    could send a visitor to another site. If you copied the token check in
    [Protecting a section](hooks.md#example-protecting-a-section-of-a-site), add its two `.encode()` calls.

## 0.7.0

-   **A hook is named `<name>.hook.early.py` or `<name>.hook.late.py`, and runs for every method.** Rename
    every hook. One that was for one method checks `request.method` first, and two hooks at one path become
    one file. A file with an old name is not a hook. See
    [Hooks and HTTP methods](hooks.md#hooks-and-http-methods).
-   **`__name__` in a handler file can have a number after the path.** Use `__file__` for the path.

## 0.6.0

-   **The kinds in a filename are words.** Rename `.ex.` to `.page.`. A file with an old name does nothing.
-   **A file is sent only where a handler sends it.** Beside each directory of files for the browser, add
    `<directory>.tree.get.py` with the one line `from cylinder import static_file as main`.
-   **A request that no page serves gets a `404` or a `405`, and not a `501`.** Rename a `501` error
    handler to `405`, and change tests and monitors that expect a `501`.
-   **A log record is written by the request.** Take out `app.wait_for_logs`. Give a slow log handler
    [a thread of its own](operations.md#a-slow-log-handler).
-   **A file is found in the listing of its directory.** If a deployment tool puts back the modification
    time of a directory, restart the app after deploying.

## 0.5.0

-   **A page handler serves the paths beneath it only when it is named `.tree.`** Rename each page handler
    that takes `remainder` to `<name>.tree.<method>.py`.
-   **A name in braces is a [placeholder](routing.md#placeholders).** Rename a file or directory named like
    `{name}` that is not meant as one.
-   **A URL is served in [one spelling](routing.md#one-spelling-for-each-url) only.** `/users/` is a `404`.
    Correct such links, or add [the hook that redirects](hooks.md#example-redirecting-a-stray-slash).
-   **`cylinder.RedirectFound` and the classes like it are gone.** Catch `cylinder.HTTPRedirect` and read
    `e.code`.

## 0.4.1

-   **A name matches only in its own letter case**, on macOS too. Correct links, tests, and `app_map()`
    names in the wrong case.

## 0.4.0

-   **Every hook between the site root and the URL runs**, and not only the closest. Take out of a hook
    what the hook above it already does.
-   **Under Waitress, `ProxyFix` does nothing.** Use Waitress's own settings: see
    [Behind a reverse proxy](deployment.md#behind-a-reverse-proxy).

## 0.3.3

-   **Two late hooks in the guide also ran on errors.** If you copied the one that sets a long
    `Cache-Control` or the one for compressed downloads, add its check of the status.

## 0.3.0

-   **Static files answer conditional and range requests.** A late hook on them sees `304`, `206`, and
    `416` as well as `200`: see
    [What a late hook sees](static-files.md#what-a-late-hook-sees-for-a-static-file).
-   **Headers and cookies survive `abort()`.** Set a header that is only for success, such as
    `Cache-Control: public`, after the last place that can abort.

## 0.2.3

-   **A parameter that Cylinder cannot supply is a `TypeError`**, and not `None`. Give an optional one a
    default.
-   **A `HEAD` request runs the `.get` file**, where a path has a `.get` and a `.default`.

## Earlier releases

See the [releases page](https://github.com/plasmacan/cylinder/releases) on GitHub.

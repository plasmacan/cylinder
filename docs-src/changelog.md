# Changelog

What changed in each release. Entries under a **Changed** heading can affect an existing app when you
upgrade.

## Unreleased

### Changed since 0.8.0

-   **Cylinder needs Python 3.11 or newer.** It ran on 3.10, which reached the end of its life in October
    2026 and gets no more security fixes. The tools that build and check Cylinder had stopped installing on
    it, and the next Werkzeug needs 3.11 as well.
-   **What `app_map()` returns is checked.** It returns `(site_dir, site_name)` or
    `(site_dir, site_name, extras)`, where the first two are a `str` or a path and `extras` is a dictionary
    or `None`. A fourth value was dropped without a word. A path returned alone, or the `None` of a lookup
    that found no webapp, failed further on, in an error that did not name `app_map()`, and a `str` of two
    letters was taken for a `site_dir` and a `site_name`. Anything but the two forms is now a `500` whose
    line in the log says what `app_map()` must return, and the types of what it returned.
-   **Cylinder is installed with a Werkzeug older than 3.2.** The package asked for 3.1.7 or newer, with no
    upper bound, so an installed copy would have taken any later Werkzeug as it came, the one that takes
    away what `static_file` calls among them. It now allows the releases that its tests have run on. The
    [design notes](design.md#what-is-not-asked-of-werkzeug) say why, and when the bound is raised.
-   **A log handler keeps a formatter of its own.** `get_app()` gave its format to every handler that it
    was passed, so a handler that came with a formatter lost it, and the format could be changed only by
    replacing `cylinder.log_formatter`. A handler that has a formatter now keeps it, and that is how the
    format is changed: see [Where logs go](operations.md#where-logs-go). A handler that has none is given
    Cylinder's format, as before. The handler of pytest's `caplog` has one, so `caplog.text` is in pytest's
    format where it was in Cylinder's.
-   **An extra parameter cannot have the name of one that Cylinder passes itself.** Where `app_map()`
    returned an extra named `logger` or `abort`, it took the place of Cylinder's own for every handler. One
    named `e`, `remainder`, or `response` was dropped without a word, and one named `request` made every
    request a `500`. Each is now a `500` whose log names the extra, as
    [a placeholder](routing.md#placeholders) with such a name already was.
-   **`site_name` is the name of one webapp, and not a path.** The second value that `app_map()` returns
    was joined to the first as a path, so it could be `"group/site"`, an absolute path, or empty. A path
    could start a site below the hooks at its root, an absolute one served a directory outside `site_dir`,
    and a directory in it could be found in another letter case where the filesystem ignores case. The name
    is now looked up as it is in the listing of `site_dir`, as every other name is looked up in a listing,
    so a path finds nothing. Webapps in different directories differ in `site_dir`: see
    [Several sites from one process](routing.md#several-sites-from-one-process).
-   **A Python file beneath a file server is sent, and a handler file is not.** `static_file` sent no file
    with an extension that Python gives to code. The rule is from the time when a file was sent wherever it
    lay, and it kept a page from loading Python that runs in the browser, as
    [Brython](https://brython.info/) does. What is never sent now is the code that runs in the site: a file
    with the name of a page handler, a hook, or an error handler, and a copy of one such as
    `admin.hook.early.py~`. Any other Python file is a file like any other, so a module of your own is sent
    where a handler serves the directory that it is in. See
    [What is never served](static-files.md#what-is-never-served).
-   **The parameters of every `main()` and `app_map()` are read with `inspect.signature()`.** A plain
    function was read in a faster way of Cylinder's own, which is gone: it was a second way to do one
    thing. A request takes longer for it, by about a quarter on Linux and an eighth on Windows where it was
    measured, which was 25 to 35 microseconds and 75 to 90.
-   **A file with the name that a hook once had is a file like any other.** A file such as
    `admin.early.default.py` was an error, and every request that looked in its directory got a `500`. That
    check is gone, with the rest of what was there only for someone who comes from an older release.
-   **An app has no `abort` and no `global_proxy` attribute.** The app that `get_app()` returns had four
    attributes, and the [reference](reference.md#get_app-options) listed two of them: `test_client()` and
    `logger`. Of the other two, `app.global_proxy` was there for Cylinder's own tests, which no longer read
    it, and `app.abort` was how the app kept the `abort` that it passes to handlers. Both are gone, so the
    app has the two attributes that the reference lists.
-   **The module says its version, and nothing else about itself.** `cylinder.__author__`, `__credits__`,
    `__email__`, `__status__`, `__license__`, and `__copyright__` are gone. The package metadata has the
    authors and the license, and two of the six disagreed with it.
-   **`cylinder.__version__` is the number alone.** It was `"v0.8.0"`, where the package metadata, and so
    `pip`, said `0.8.0`. It is now `"0.8.0"`. The tag of a release keeps its `v`.

### Fixed since 0.8.0

-   **A request whose error handling fails keeps its headers, its late hooks, and its cleanup.** Where the
    `500` handler raised, called `abort(500)`, or could not be run, Cylinder sent a new `500` that had
    nothing of the response before it. The headers that hooks had set were gone, no late hook ran, and what
    was registered with `response.call_on_close()` never ran, so a site that closes its database connection
    that way left one open for each such request. The same happened for a redirect to a location with a
    line break in it. The `500` now takes the place of the response as any error does, and what the `500`
    handler itself had set or registered before it failed is kept as well: see
    [Cylinder always answers](errors.md#cylinder-always-answers).
-   **A response that cannot be sent is answered by Cylinder.** Werkzeug reads a `Location` as a URL when
    it writes the headers of a response, and raises for one that it cannot read, such as `//[`. That was
    after Cylinder had finished with the request, so the exception went to the WSGI server: nothing was
    logged, and what was registered with `response.call_on_close()` never ran. A redirect to the `next` of
    a login form could be made to do it by whoever wrote the link. Such a response is now a plain `500`,
    logged, with its cleanup.
-   **A placeholder that is refused is answered by the files above it.** A second placeholder in one
    directory, or one with the name of another parameter, got a plain `500`: no error handler ran and no
    late hook, so a header that a late hook at the root sets was missing from it. The `500` handler and the
    late hooks for the path of the directory, and for every path above it, now run for it.
-   **`static_file` answers `If-Match` and `If-Unmodified-Since` itself.** Werkzeug sent the whole file
    with the `412` of a tag that was not the file's, took `If-Match: *` for such a tag, and did not look at
    the header for a `Range` that it could serve, so a download in parts went on with a file that had
    changed. It did nothing with `If-Unmodified-Since`. A request whose `If-Match` fails is now aborted
    with a `412`, before any other header is looked at, and so is one with no `If-Match` and an
    `If-Unmodified-Since` that the file is newer than.
-   **A `Host` header cannot send an exception to the server.** Cylinder read `request.url` for its log
    before anything could catch what that raises, and Werkzeug raises for a `Host` that it cannot make a
    URL of, such as `[::1.2.3.999]`. One header from any client was a traceback in the server, with no line
    in Cylinder's log and no hook run. The URL in the log is now put together without it, in ASCII with
    everything else percent-encoded, so `/é` is logged as `/%C3%A9`. A log file in an encoding that could
    not hold a character of a URL lost the line for that request, and no longer does.
-   **A record from a logger beneath the app's own is written.** A record logged through
    `logger.getChild("billing")`, or through `logging.getLogger("cylinder.billing")`, had no `request_id`
    and no `timestamp`, so it could not be formatted, and was lost with an error on standard error.
-   **A copy of a hook or of an error handler is not sent.** `static_file` held back a file whose name had
    the whole suffix of a handler file in it, as `admin.hook.early.py~` has. A copy that is named before
    the `.py` did not: a file server sent the source of `admin.hook.early - Copy.py`, which is what Windows
    names a copy, and of `admin.404.old.py`. A name is now held back if it has the part that says what a
    handler file is, with `.py` anywhere after it.
-   **An error is not saved as the download that it took the place of.** A `Content-Disposition` header
    that was set before a request was aborted stayed on the error response, and on a redirect and on the
    `500` for an uncaught exception. So where a late hook refused a download, a browser saved the error
    page as a file, under the name of the download. Cylinder left behind the headers on a list that it took
    from Werkzeug, and this one was not on it. `Content-Disposition` is now left behind, and so are five
    more that say something about a body that is gone, or what to do with it. A client checks the body
    against `Content-Digest`, `Repr-Digest`, and `Digest`. And `X-Accel-Redirect` and `X-Sendfile` tell a
    proxy to send a file in place of the body, so a proxy was still told to send a file that a late hook
    had refused. [What survives an abort](errors.md#what-survives-an-abort) lists every header that is not
    kept.
-   **A `Range` request reads the part of a file that it is sent.** `static_file` read a file from its
    start up to the end of the range, and sent the range alone. Where it was measured, a request for the
    last 864 bytes of a file of 64 megabytes read all of it, which is what a player asks for when a visitor
    skips to the end of a video. The file is now read from the first byte of the range. What a client is
    sent is as it was.
-   **A handler file is run when its turn comes, and not when it is found.** Cylinder ran the code outside
    `main()` of every file of a request, the page and the late hooks among them, before the `main()` of the
    first early hook. So the top of a page ran for a request that an early hook then turned away. And a
    file that failed there, as one with a syntax error does, was answered before any hook had run: a
    visitor that a hook would have turned away with a `401` got a `500`, no late hook ran on that `500`, so
    a header set in one was missing from it, and an error handler file that failed got a plain `500`
    without the `500` handler. Each file is now run from its first line when it is about to answer, and one
    that fails outside `main()` is answered as
    [one whose `main()` raises](errors.md#cylinder-always-answers).
-   **The log gives the path of a handler file, without a number after it.** While two requests run the
    top-level code of one handler file at once, the module of the second is named for the path with a
    number after it, such as `users.page.get.py#2`. Cylinder wrote that name into its own log: in the
    `DEBUG` lines that say which file a request was passed to and how long the file took, and in the error
    for [a parameter that is not there](handlers.md#asking-for-something-that-is-not-there). Those now give
    the path of the file, which is the same for every request. `__name__` in the file itself is as it was.
-   **The time that a request took is measured on a clock that only goes forward.** Cylinder read the
    system clock when a request arrived and again when it was answered, and logged the difference. When
    that clock was corrected in between, as a time service corrects it, the time in the log was too long,
    too short, or less than zero. The times in the log, for each request and for each handler file, are now
    measured with `time.perf_counter()`.
-   **An annotation that cannot be run no longer stops a handler that is not a plain function.** Since
    Python 3.14 an annotation is run when something asks for it, and not where it is written. For a
    `main()` or an `app_map()` that is a decorated function, a method, a partial, or an object that can be
    called, Cylinder asked. So one with an annotation that names a type which only a type checker imports
    got a `500` for every request. Cylinder now reads the parameters without running the annotations. A
    plain function was not affected.
-   **The error for [a parameter that is not there](handlers.md#asking-for-something-that-is-not-there)
    does not need the function to have a name.** For a `main()` or an `app_map()` that is a partial or an
    object that can be called, the message could not be built, and an `AttributeError` took its place. The
    message now starts with the path of the handler file, or with `app_map()`, and asks the function for
    nothing.

### Improved since 0.8.0

-   **Cylinder does three things itself that it asked Werkzeug for.** The development branch of Werkzeug
    3.2, as it stood in December 2026, marks `get_path_info()`, `is_entity_header()`, and
    `Response.set_etag()` for removal in 4.0. Cylinder now reads the path of a URL from the WSGI
    environment, keeps its own list of the
    [headers that an error does not carry over](errors.md#what-survives-an-abort), and sets the `ETag` of a
    static file as a header. That changes nothing that a client is sent, on any Werkzeug. With 3.2
    something would have changed: Werkzeug's list of those headers is cut from ten to four there, and an
    error would have carried over the `Last-Modified` of a file that a late hook refused. `static_file`
    still calls `Response.make_conditional()`, which that branch marks too, because what takes its place is
    in no earlier Werkzeug. Cylinder's own tests now fail on any warning, so the next call that is marked
    is seen when its warning first appears. The [design notes](design.md#what-is-not-asked-of-werkzeug)
    have the rest.

### Documentation since 0.8.0

-   Operations says [which header to name](operations.md#request-ids) in `request_id_header`: one that your
    proxy sets on every request, in place of what a client sent. Cylinder uses the value as it arrives, so
    with any other header a client chooses the ID that its requests are logged under. The
    [security checklist](security.md#behind-a-proxy) says so too.
-   The contributing guide describes a third job in CI, which runs the tests on Windows and on macOS. The
    tests for junctions and for names in another letter case ran only on the machine of whoever ran them.
-   [Design notes](design.md) is a new page for someone who reads or changes the framework itself. It says
    why the code is written the way it is, with what was measured and what was considered and not done: why
    a name is looked up in a listing, what is kept between requests, and why a handler file is run for
    every request. The longer of those reasons were comments in the code, and the code is shorter for it.
-   The home page no longer keeps a link target for each section that the README of v0.2.3 links to, and
    the pages no longer say what to do with a hook that still has the name it had before 0.7.0.
-   The README and the home page say how Cylinder differs from what you might use in its place: from Flask,
    FastAPI, and Django, where routes are registered in code, and from
    [other file-based routers](index.md#compared-with-other-file-based-routers).
-   [Limits](limits.md) is a new page that says what Cylinder does not do, and what to use in its place.
    The list was in Large applications, which now points to the page, and the home page had part of it.
-   The security checklist says that
    [nothing in a request is checked](security.md#nothing-in-a-request-is-checked-for-you): Cylinder has no
    schemas and no typed parameters, so a handler checks what it uses.
-   The [skill file for AI assistants](ai-assistants.md) is rewritten around what an assistant needs to
    build an app. It now gives the order a request runs in, the content type that a response starts with,
    how a hook passes data to a page or answers a request itself, how to make the errors of an API JSON,
    and what Cylinder leaves to other libraries. It no longer says that a file with the name a hook once
    had is an error, which has not been true since such a file became a file like any other, and it no
    longer links to the design notes and the changelogs, which no app needs.
-   Errors and redirects says that `abort()` can be given
    [the response itself](errors.md#ending-a-request-with-the-response-itself), which ends a request with a
    response of your own making. Nothing said so. Hooks has
    [an example](hooks.md#example-answering-a-preflight-request) that uses it to answer the `OPTIONS`
    request that a browser sends before a cross-origin one.
-   Static files says that a linter reports the [one-line file server](static-files.md#serving-files) as an
    unused import, that `ruff check --fix` deletes it, and how to mark the line.

## 0.8.0

### Changed in 0.8.0

-   **Only a page handler reads the request body without saying so.** `app_map()` and early hooks were
    already given a request whose body could not be read. Error handlers and late hooks were not, so the
    body of a request that an early hook had turned away could still be read by the error handler that
    answered it, or by a late hook. They are now given the same request as an early hook: reading the body
    there raises an error, and the request gets a `500`, unless the code sets `request.shallow = False`
    first. That holds on every request, so a late hook that reads the body fails the first time it runs,
    and not the first time a visitor is turned away. What a page handler has already read is still there
    for them: `request.form`, `request.get_json()`, and `request.get_data()` return what they returned to
    the page handler. **If an error handler or a late hook reads the request body, put
    `request.shallow = False` before the line that reads it.** See
    [Only a page handler reads the request body](handlers.md#only-a-page-handler-reads-the-request-body).
-   **An uncaught exception is logged whether or not a `500` handler answers for it.** Cylinder logged the
    traceback only where a site had no `500` error handler, and left it to the handler where it had one. A
    `500` handler that only built the error page, as the two-line ones in
    [Building a JSON API](json-apis.md#errors-as-json) do, kept every traceback out of the log. The
    traceback is now logged before the `500` handler is looked for. The same goes for an exception in
    another error handler or in a late hook, and for `abort(500)`. **If your `500` handler logs the
    traceback, take that line out, or every traceback is logged twice.** See
    [Uncaught exceptions](errors.md#uncaught-exceptions).
-   **A file is kept back as Python only where its name has a Python extension.** Beneath a handler that
    serves files, any name that contained `.py` was taken for a Python file, so `summary.pypi.csv` and
    `happy.pyramid.png` got a `404`. A file is now kept back where its name has `.py`, `.py` and one more
    letter, such as `.pyc`, or `.pyzw`, with no letter after it: `handler.py~`, `handler.py.bak`, and
    `handler.py2` are kept back as before. **A file whose name has `.py` with two or more letters straight
    after it, other than `.pyzw`, is now sent where a handler serves its directory. If you keep a copy of
    source under such a name, as `handler.pybak` is, move it out of the directories that are served.** See
    [What is never served](static-files.md#what-is-never-served).

### Documentation in 0.8.0

-   **The hook that [redirects a stray slash](hooks.md#example-redirecting-a-stray-slash) could send a
    visitor to another site.** The hook in the guide put `request.path` into the `Location` of its redirect
    as it was. That path has the client's percent-encoding undone, so `/%09/evil.example/` was sent on to
    `//evil.example`, which a browser reads as another site, and `/a%3Fb/` to `/a?b`. The hook now encodes
    the path again with `urllib.parse.quote()`. **If you copied the hook from the guide, copy it again.**
    Security has a new section on [where a redirect may go](security.md#redirect-only-where-you-mean-to).
-   The token check in [Protecting a section](hooks.md#example-protecting-a-section-of-a-site) compares
    bytes. `hmac.compare_digest()` raises an error for a `str` that is not ASCII, so a client that sent
    such a token got a `500` where it should get a `401`. **If you copied that hook, add the two
    `.encode()` calls.**
-   Handlers says why
    [only a page handler reads the request body](handlers.md#only-a-page-handler-reads-the-request-body): a
    request is let in before anything is done with its body, and code that reads the body by mistake fails
    at once. It shows how a hook that needs the body, as a CSRF check on a form field does, opts in after
    its other checks.
-   The skill file for AI assistants named hooks as they were named before 0.7.0 in its list of filenames,
    so an assistant could write a hook that is now an error. It names them as they are.
-   The title of every page said that the documentation was for version 0.4. It now gives the version in
    the code.
-   The contributing guide gives the Python that its tools need, 3.12, and the command that enters a
    virtual environment outside Windows. It also says that the workflow which turns on auto-merge is
    started only because an Actions policy in the settings of the repository allows its event.
-   The releases before 0.5.0 have moved to [a page of their own](changelog-older.md), because this page
    had reached the length that every page is kept under.

## 0.7.0

### Changed in 0.7.0

-   **A hook is named `.hook.early` or `.hook.late`, and no longer for a method.** A hook was named for a
    method, as a page handler is: `admin.early.get.py` ran for `GET`, and `admin.early.default.py` for
    every method that had no hook of its own at that path. So a check in a hook could miss a method, in
    three ways. A hook named `.get` did not run for a `POST`. A hook for one method, put beside a
    `.default` hook, ran in its place: adding `admin.early.post.py` took the login check in
    `admin.early.default.py` away from every `POST`. And a method that no file can be named for ran only
    the `.default` hooks. A hook now runs for every request beneath its path, whatever the method, and is
    named for what it is: `admin.hook.early.py`, `admin.hook.late.py`. One that treats a method differently
    checks `request.method`. The word `hook` in the middle keeps every filename to one reading:
    `book.page.early.py` is the page that answers a method called `EARLY`, and cannot be taken for a hook.
    **Rename every hook file when you upgrade. A `.default` hook is renamed as it is. A hook that was named
    for a method now runs for every method, so give it a check on `request.method` first, and remember that
    a `.get` hook ran for `HEAD` too. Where a path had both, put the two into one file. A file that keeps
    its old name is an error, and is not passed over: every request that looks in its directory gets a
    `500`, and the log says what to name the file.** This script renames the `.default` hooks beneath the
    directory it is run in, and lists the others for you to do by hand:

    ```python
    # rename_hooks.py: run it once, in the directory that holds your webapps
    import pathlib
    import re

    for path in sorted(pathlib.Path(".").rglob("*.py")):
        old = re.fullmatch(r"(.+)\.(early|late)\.([a-z]+)\.py", path.name)
        if old and old[3] == "default":
            path.rename(path.with_name(f"{old[1]}.hook.{old[2]}.py"))
        elif old:
            print(f"by hand: {path} was for {old[3].upper()} only")
    ```

    See [Hooks and HTTP methods](hooks.md#hooks-and-http-methods).

-   **`__name__` in a handler file can have a number after the path.** It was always the path of the file.
    It still is, except while another request is running the top-level code of the same file: for that long
    it is the path with a number after it, such as `users.page.get.py#2`. Each request runs a handler file
    as a module of its own, and the fix below needs each of those modules to have a name that no other has.
    The second request is given another name, and does not wait for the first. **If a handler file uses
    `__name__` as its path, use `__file__` there.** See
    [What belongs at the top of a handler file](handlers.md#what-belongs-at-the-top-of-a-handler-file).

### Fixed in 0.7.0

-   **A dataclass in a handler file can have annotations that are strings.** A handler file that defined a
    `@dataclass` under `from __future__ import annotations`, or with any annotation written as a string,
    answered every request with a `500`. The traceback ended inside `dataclasses`, with
    `AttributeError: 'NoneType' object has no attribute '__dict__'`. To read an annotation that is a
    string, `dataclasses` looks up the module of the class in `sys.modules`, and Cylinder ran a handler
    file as a module that was not there. A handler file is now in `sys.modules` under its `__name__` while
    its top-level code runs, as a module that is being imported is, so any other library that looks up the
    module of a class as the class is built finds it too. It is taken out again once that code has run, so
    that nothing is kept from one request to the next. Code in `main()` that looks up the module of a
    class, as `pickle` does, therefore still fails: define such a class in a module that the file imports.

### Improved in 0.7.0

-   **Requests are faster.** Three things that Cylinder did for every request took longer than they had to.
    It resolved the directory that holds the webapps through `pathlib`, which takes half as long again as
    asking the operating system. It read the parameters of `app_map()` and of every `main()` with
    `inspect.signature()`, where a plain function can be asked itself. And it made the import spec of each
    handler file anew, which it now keeps with the compiled code of the file. In a benchmark of small
    pages, a request took 35% to 37% less time on Linux and 23% less on Windows. How a request is answered
    has not changed, and a handler file still runs for every request.

## 0.6.0

### Changed in 0.6.0

-   **The kinds in a filename are words: `page`, `early`, and `late`.** A page handler was named `.ex.`, an
    early hook `.eh.`, and a late hook `.lh.`, and nothing said what the letters stood for. The kind is now
    the word this documentation uses for it: `users.page.get.py`, `admin.early.default.py`,
    `admin.late.default.py`. `.tree.` handlers and error handlers keep their names. **Rename every handler
    and hook file when you upgrade. A file that keeps its old name is no longer a handler or a hook. It
    does not run and nothing reports it, so a hook that checks a login would stop checking.** This script
    renames every such file beneath the directory it is run in:

    ```python
    # rename_handlers.py: run it once, in the directory that holds your webapps
    import pathlib
    import re

    new_kind = {"ex": "page", "eh": "early", "lh": "late"}

    for path in pathlib.Path(".").rglob("*.py"):
        name = re.sub(r"\.(ex|eh|lh)(\.[^.]+\.py)$", lambda found: f".{new_kind[found[1]]}{found[2]}", path.name)
        if name != path.name:
            path.rename(path.with_name(name))
    ```

-   **A file is sent only where a handler sends it.** Every file in a webapp's tree that was not Python
    used to be public at its own path, as in the directory of a PHP site. A file that landed in the tree by
    mistake, such as a database, an export, or a template, was sent to anyone who asked for it. No file is
    sent by itself any more. Cylinder's file server is now an ordinary page handler,
    `cylinder.static_file`, and a file is sent only beneath a handler file that uses it. **After upgrading,
    every static file gets a `404` until a handler serves it. For each directory of files for the browser,
    add `<directory>.tree.get.py` beside it, with the one line `from cylinder import static_file as main`.
    For a single file such as `robots.txt`, add `robots.txt.page.get.py` beside it with the same line. To
    serve every file in the site as before, put the line in `<webapp>.tree.get.py`, beside the webapp's
    directory.** Three things follow from the file server being a page handler. A page handler closer to
    the URL answers in its place, where a file used to win over every handler. A request with another
    method gets a `405`, as it does at any other page. And a handler of your own can call `static_file` and
    change the response it returns, which takes the place of a late hook that has to check the status.
    `cylinder.DirectFileServe`, which was never documented, is gone. See [Static files](static-files.md).
-   **A request that no page handler serves gets a `404` or a `405`, and no longer a `501`.** A request
    with any method but `GET` and `HEAD` that no page handler served got `501 Not Implemented`, whether or
    not anything was at the URL. A `501` is a server error, so a `POST` to a URL that never existed counted
    against the server in its monitoring, and the response told a client nothing about what the URL does
    accept. The response now says what is at the URL. If it has no page handler for any method, that is a
    `404 Not Found`, whatever the method. If it has one for other methods, it is a
    `405 Method Not Allowed`, and the `Allow` header lists the methods that have a file. `GET` is no
    exception: a `GET` to a URL that has only a `.post` file used to get a `404`, and now gets a `405`. A
    method that no file can be named for still gets a `501`. **If a site has an error handler file for
    `501`, name it for `405`, and check that its `404` handler suits a request with any method. If a test,
    a client, or a monitor expects one of the old statuses, change what it expects. A `.default` page
    handler that only calls `abort(405)` can be removed.** See
    [When nothing matches](routing.md#when-nothing-matches).
-   **Log lines are written by the request, and no longer by a background thread.** Cylinder put every log
    record on a queue for a background thread to write, so that a slow log handler could not hold up a
    response. Handing each record to that thread cost more than writing it. Where it was measured, behind
    an HTTP server on Linux that served one request at a time, a small page was served 10 percent faster
    without the thread at the `INFO` level and 33 percent faster at `DEBUG`. Each record is now written by
    the thread that logs it, so the lines of a request are written by the time its response is returned.
    **`app.wait_for_logs`, `app.log_queue`, and `cylinder.log_queue_length` are gone, and so is the rule
    that the oldest waiting records are dropped when the queue is full. Remove `app.wait_for_logs = True`
    from your tests: there is nothing left to wait for. If your `log_handler` is slow, as one that sends
    each record over the network is, give it a thread of its own, or it holds up every response that
    logs.** See [A slow log handler](operations.md#a-slow-log-handler).
-   **Every file is found in the listing of its directory.** 0.5.0 began to keep the names in each
    directory on the way to a URL, and used them to tell a name from the value of a placeholder. Handlers,
    hooks, error handlers, and static files were still looked for on disk on every request, one possible
    filename at a time. They are now looked up in the same listings, so a request asks the disk about each
    directory once, and not about each file that might be in it. Where it was measured, a page three
    directories down with two hooks above it took a third less time on Linux and half the time on Windows.
    Which file answers a URL has not changed. What has changed is how far a stale listing reaches. **If a
    deployment tool puts the modification time of a directory back after adding or removing a file in it,
    no file it added is found and a file it removed gets a `500`, until that time changes or the app
    restarts. That used to affect placeholders only. Restart the app after deploying with such a tool.**
    See [Reloading and restarts](operations.md#reloading-and-restarts).

### Fixed in 0.6.0

-   **A handler file saved twice in one second is no longer served from its first save.** Cylinder keeps
    the compiled code of a handler file until the file's modification time or size changes. Some
    filesystems keep times in whole seconds, and there a second save in the same second that left the size
    as it was looked like no change: the old code kept answering until the file was saved again. The code
    is now kept only once the file's modification time is more than two seconds old, which is the rule the
    listing of a directory already followed. See
    [Reloading and restarts](operations.md#reloading-and-restarts).

### Documentation in 0.6.0

-   Routing says that [links are passed over](static-files.md#what-is-never-served): nothing is served or
    run through a symbolic link or a Windows junction. That was already so, and nothing said it. Security
    adds what follows for [a hook that is a link](security.md#a-hook-runs-for-every-method).
-   [Building a JSON API](json-apis.md#refusing-other-methods) no longer writes a `.default` file for each
    resource to refuse other methods, because the `405` now needs no code.
-   [Static files](static-files.md) has a page of its own. It holds the sections on caching, compressed
    files, and what is never served, which were part of Routing, and Routing keeps a short section that
    points to it. The recipes that set headers on files now call `static_file` from a handler.

## 0.5.0

### Changed in 0.5.0

-   **A page handler serves the paths beneath it only when it is named `.tree.`** A handler used to take on
    the paths beneath its own by asking for `remainder`, so a parameter decided routing. The filename
    decides it now, like everything else about a route: `files.tree.get.py` serves `/files` and every path
    beneath it that has no closer match, and `files.ex.get.py` serves `/files` only. **Rename every page
    handler that serves deeper paths from `<name>.ex.<method>.py` to `<name>.tree.<method>.py`. They are
    the page handlers that have `remainder` among their parameters.** One that is not renamed serves its
    own path only: the URLs beneath it get a `404`, or a `501` for a method other than `GET` and `HEAD`,
    and its `remainder` is always `[]`. `remainder` is still passed to any handler, hook, or error handler
    that asks for it, and asking no longer changes anything. At the same path and for the same method, an
    `.ex.` file wins over a `.tree.` file. A handler file that is passed over is no longer run to see what
    it asks for, so the code at the top of it does not run for that request. See
    [Handlers for a whole tree](routing.md#handlers-for-a-whole-tree).
-   **A name in braces is a placeholder.** A file or directory named `{name}`, where `name` is a Python
    identifier, now answers for any one segment of a URL. It used to match only a segment spelled the same
    way, braces included. **If a webapp has a file or directory with such a name, rename it.**
-   **A file that is added, removed, or renamed is noticed through the modification time of its
    directory.** Cylinder used to look for each file by name on every request. It now reads the names in
    each directory on the way to a URL, keeps them, and reads them again when the modification time of the
    directory changes. **If a deployment tool puts the modification times of directories back after
    changing what is in them, restart the app after deploying.** See
    [Reloading and restarts](operations.md#reloading-and-restarts).
-   **A URL is served in one spelling only.** `/users/`, `/users//123`, `/./users`, `/x/../users`, and a
    path with a backslash in it used to be answered as the URL they resemble. A rule in a reverse proxy, a
    firewall, or a CDN that named `/admin` did not apply to `//admin` or `/admin/`, and Cylinder served the
    page all the same. Such a URL is now answered like any other that no page serves: the hooks on the way
    to it run, and then the error handler for `404`, or for `501` when the method is not `GET` or `HEAD`.
    **If a link, a form, or a client of an API uses a URL with a slash at the end or a slash too many,
    correct it, or add [the hook that redirects](hooks.md#example-redirecting-a-stray-slash).** See
    [One spelling for each URL](routing.md#one-spelling-for-each-url).
-   **The exception classes for redirects have no names of their own.** `cylinder.RedirectFound` and the
    four classes like it are gone. `cylinder.HTTPRedirect`, which every redirect is an instance of, is
    unchanged, and `e.code` says which redirect it is. Nothing in the documentation used the names, so this
    matters only to code that caught one of them.

### Fixed in 0.5.0

-   **What a `500` handler aborts with is final, whatever it is answering for.** When an error handler
    raised an exception and the `500` handler then redirected or aborted with another status, the client
    got a plain `500`. It now gets what the `500` handler chose, as it already did when the exception came
    from a page handler. See
    [Aborting from an error handler](errors.md#aborting-from-an-error-handler-or-from-app_map).

### Added in 0.5.0

-   **Placeholders put the dynamic part of a URL in a filename.** `users/{user_id}.ex.get.py` handles
    `/users/123`, and `main()` can ask for `user_id`, which is `"123"`. A placeholder stands for exactly
    one segment, so `/users/123/extra` is a `404` without any code. It can be a directory, which routes a
    nested URL such as `/users/123/posts/456`, and hooks and error handlers can be named with one. A file
    or directory named for a segment always wins over a placeholder. See
    [Placeholders](routing.md#placeholders).
-   **Python 3.14 and 3.15 are listed as supported.** The tests now run on Python 3.15, the newest release,
    as well as on 3.10, the oldest that Cylinder supports.

### Documentation in 0.5.0

-   [Building a JSON API](json-apis.md) uses a placeholder for `/API/users/<id>`, so its handlers no longer
    take a path apart. Its new section on [nested resources](json-apis.md#nested-resources) replaces the
    advice in Routing to keep URLs flat, which described a limit that placeholders remove.
-   Security explains that
    [a placeholder's value comes from the client](security.md#a-placeholders-value-comes-from-the-client).

## Older releases

Releases before 0.5.0 are on [a page of their own](changelog-older.md).

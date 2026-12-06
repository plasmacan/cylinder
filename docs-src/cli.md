# The cylinder command

Cylinder is installed with a command, `cylinder`, that answers two questions about an app from its source:
which files answer a request, and what in the app is wrong.

```bash
cylinder explain cylinder_main.py GET /users/123
cylinder check cylinder_main.py
```

## It reads an app and runs none of it

The command is given the script that makes the app with `get_app()`, such as `cylinder_main.py`. It reads
the source of the script, the listings of the webapp's directories, and the source of its handler files,
and that is all it does.

-   **Nothing of the app runs.** Not the script, no handler file, no hook, no error handler, and no
    `app_map()`. Nothing is imported either, so the code at the top of `cylinder_main.py` does not run. A
    request is never sent.
-   **Nothing is written.** The command keeps no cache, and it never imports what it reads, so not even
    bytecode is written beside a handler file. What an app has stored is as it was.
-   **It needs only the files.** The packages that the app imports and the environment that it is
    configured from can be missing, as they are in a pre-commit environment.

So it is safe to run at any time, on any checkout, by a person or by an [AI assistant](ai-assistants.md).

What it says of a request is what a server does with it, because it finds the files with the same functions
of `cylinder.py` that find them for a server. A test holds the two together.

## How it reads the app

`app_map()` is the function that the script gives `get_app()` or `get_asgi_app()`, wherever the script
defines it, or else the one named `app_map`. It is read, and not run, so the command takes from it what the
script writes out:

-   **The webapp.** The directory and the name that `app_map()` returns, written as a `str`, `__file__`, or
    what `pathlib` and `os.path` make of them, such as `Path(__file__).parent / "webapps"`. A relative
    directory is taken from the directory of the script, as it is when the server is started there.
-   **The extras.** The keys of the dictionary that `app_map()` returns as its third value.
-   **The statuses of `abort_extra`.** The keys of the dictionary that `get_app()` is given, or none where
    it is given no `abort_extra`.

A name that the script gives a value once, such as `HERE`, is followed to its value.

Some scripts decide which webapp to serve as they run: from a table of hostnames, an environment variable,
or what a function returns. Then the command says that it cannot tell, and exits with `2`. Give it the path
of the webapp instead, which is the directory that its pages are in, and name the extras with
[`--extras`](#extra-parameters):

```bash
cylinder check my_webapps/webapp1 --extras config,db
```

## Which files answer a request

`cylinder explain <app> <method> <url>` prints the files that run for a request, in the order they run.
This is the [chat example](https://github.com/plasmacan/cylinder/tree/main/examples/chat), from its own
directory:

```text
$ cylinder explain cylinder_main.py DELETE /api/admin/bans/42
DELETE /api/admin/bans/42

Runs, in this order:
  early hook  webapps/chat.hook.early.py                           main(request, response, abort)
  early hook  webapps/chat/api/admin.hook.early.py                 main(request, response, abort, store)
  page        webapps/chat/api/admin/bans/{ban_id}.page.delete.py  main(response, logger, store, ban_id)
  late hook   webapps/chat/api.hook.late.py                        main(response, e)
  late hook   webapps/chat.hook.late.py                            main(request, response, nonce)

Error handlers on its path, each for its status:
  404         webapps/chat.404.py                                  main(response, render_template, nonce)
  500         webapps/chat/api.500.py                              main(response, request_id)

Placeholder: ban_id = "42"
Asked of app_map(): nonce, render_template, store

Found nothing wrong.
```

-   The hooks and the page are in
    [the order a request runs them](reference.md#the-order-a-request-runs-in). Beside each is the signature
    of its `main()`, which names [what it is passed](handlers.md).
-   The error handlers are the closest one for each status. An error with any other status is answered with
    Werkzeug's own page.
-   `Asked of app_map()` lists the names that are neither Cylinder's own parameters nor placeholders, so
    each has to be an [extra](composition.md#extra-parameters-on-main). Read `app_map()` to see how it is
    made.
-   The last lines are what `check` finds in the script and in these files.

Where no page serves the request, the line for the page says how it is answered:

```text
  page        none serves it: the request is a 405, with Allow: DELETE
```

The URL can be a path, as above, or a whole URL with its host and query, of which the path is used. A value
with a space or another character that a URL encodes is given encoded, as `/users/a%20b`. In Git Bash on
Windows give the whole URL, such as `http://localhost/users/123`: Git Bash turns an argument that starts
with a slash into a Windows path.

## What is wrong in an app

`cylinder check <app>` reads `app_map()`, and every handler file that a URL can reach:

```text
$ cylinder check cylinder_main.py
Read 11 handler files of webapps/shop.
webapps/shop.302.py: error: never runs: a redirect runs no error handler [error-status]
webapps/shop.hook.early.py:2: error: reads request.form without setting request.shallow = False first [body]
webapps/shop.hook.early.py:3: error: abort(302) needs the URL to redirect to [redirect]
webapps/shop.page.get.py:2: error: main() can end here without returning the response [return]
webapps/shop/cart.page.get.py:1: error: main() asks for 'session', which nothing passes it [parameter]
webapps/shop/docs/index: warning: serves /docs/index, and not /docs: Cylinder has no index files [index]
webapps/shop/users.hook.late.py:1: error: main() asks for 'user_id', which only a URL through {user_id} has [parameter]
webapps/shop/users/admin: warning: /users/admin is a 404: this name takes it from {user_id}, and has no page [shadowed]
Found 6 errors, 2 warnings.
```

Each finding is a path, a line where it has one, a level, a sentence, and a code. What is wrong in
`app_map()` is reported against the script.

-   An **error** is a request that Cylinder answers with a `500`, or a file that never runs. With
    [`--openapi`](#an-openapi-document) it is also a method and path that the document and the webapp
    disagree about. The command exits with `1` when it finds one.
-   A **warning** is probably a mistake, and can be meant. With warnings alone the command exits with `0`,
    as it does with nothing to report.
-   Arguments that cannot be used, such as a path that is no webapp, exit with `2`. So does a file or a
    directory of the webapp that cannot be read, and a script whose webapp only running it would tell.

A character that the output cannot encode is printed as an escape, such as `\xe9`: the output of a pipe on
Windows encodes few.

### Extra parameters

A handler that asks for a name that nothing passes is a `500`, and the commonest cause is a misspelled
[extra](composition.md#extra-parameters-on-main). Given the script, the command reads the extras from what
`app_map()` returns, and a name that is none of them is an error.

Given the path of a webapp, or a script whose extras only running it would tell, such as a dictionary that
a function builds, the command takes every such name to be an extra. It lists them with the number of files
that ask for each, and a name that one file asks for is worth a look. Name the extras, and any other name
is an error:

```bash
cylinder check webapps/shop --extras sessions,db
```

`--extras ""` says that there are none. Given with a script, the option takes the place of what the script
says. `explain` takes it too.

### Leaving a finding out

`--ignore` takes the codes of the findings to leave out, which then do not count toward the exit status:

```bash
cylinder check cylinder_main.py --ignore cookie,shadowed
```

## What it catches

Cylinder's rules are few, and the command knows each of them. It holds every file of the app to them at
once, so a slip shows up as it is made, and not on the first request that reaches it. Each finding below
says what it means and what to do. An **error** is certain to fail, and a **warning** is very likely a
slip: one that is meant can be [left out](#leaving-a-finding-out).

### Handler files

-   **`syntax`**, an error. The file does not compile, so a request that reaches it is a `500`. The line is
    where Python stopped reading.
-   **`main`**, an error. The file names nothing `main`, so Cylinder has nothing to call in it. Name the
    function `main`, or give the file the one line of the [file server](static-files.md).
-   **`parameter`**, an error. `main()` asks for a name that nothing passes it: not one of
    [Cylinder's parameters](handlers.md#handler-parameters), a placeholder on its path, or an
    [extra](#extra-parameters). A misspelling is the usual cause. A name that only some requests have, such
    as a placeholder beneath a hook, takes a default value. Where the file may run only beneath the
    placeholder, as a `.tree.` file with a `.page.` file for its method beside it, or an error handler for
    any status but `404`, the finding is a warning.
-   **`return`**, an error. `main()` can end without giving back the response or a `str` or `bytes`: it
    reaches its last line, returns `None`, a dict, a tuple, a number, or a new `Response`, or it is a
    generator. Return the [one response](handlers.md#one-response-for-the-whole-request) that it was given.
    A `main()` that ends in a call is taken to be right, since the call may be `abort()`, and so is a
    `return` right after a call.
-   **`state`**, a warning. The top of the file keeps something that
    [starts again on every request](handlers.md#what-belongs-at-the-top-of-a-handler-file): a global, a
    cache, a list or a dict that a function changes, or a class, which is a new class each time. So a
    counter stays at one, an object stored in one request is no instance of the class in the next, and a
    SQLAlchemy model is declared a second time. Keep it in a module, or make it in `cylinder_main.py` and
    pass it through `app_map()`. A list or a dict that no function changes is a constant, and is left out.
-   **`exception`**, a warning. An early hook or a page asks for `e`, which is always `None` there: an
    error handler and a late hook are the files that are given an error.
-   **`async`**, an error. An `async def` is given where Cylinder runs a plain function: to
    `response.call_on_close()`, which then never runs it, or as a streamed body, which a server cannot
    send. Release an async resource in the `main()` that took it, and stream with a plain generator, as
    [Cleaning up](async.md#cleaning-up) and [Streamed responses](async.md#streamed-responses) show.

### Requests and responses

-   **`body`**. `app_map()`, a hook, or an error handler reads the request body without
    [saying so first](handlers.md#when-a-hook-or-an-error-handler-needs-the-body). It is an error in
    `app_map()` and in an early hook, which run before any page, so that every request through them is a
    `500`. It is a warning in a late hook or an error handler, which can use what a page has already read,
    and fails on a request that no page read, such as one that an early hook turned away. Set
    `request.shallow = False` after the checks that need no body. The line is looked for in the file
    itself.
-   **`answer`**, a warning. An early hook returns a body, or sets an error status, without `abort()`. The
    page runs after it all the same, and its answer takes the place of the hook's. Call `abort()` with the
    status, or [`abort(response)`](errors.md#ending-a-request-with-the-response-itself) to send the
    response that the hook set up.
-   **`redirect`**, an error. `abort()` with the status of a redirect and no URL to go to. Give it one:
    `abort(302, "/login")`.
-   **`location`**, a warning. A redirect goes to a path of the site that no page serves, such as one with
    a slash at its end, which is a `404` in [one spelling only](routing.md#one-spelling-for-each-url). A
    path that another server answers, as a proxy may for `/static`, is taken for a `404` too: leave the
    finding out there.
-   **`open-redirect`**, a warning. A redirect's location starts with a value from the request, as
    `request.args.get("next")`, which a link from anywhere can set to another site. Take such a destination
    [only where you expect it](errors.md#redirecting-to-a-url-from-the-request). A location that starts
    with a path of the site, as `"/login?next=" + quote(request.path)` does, is left out.
-   **`abort-status`**. `abort()` with a status that neither Werkzeug nor the
    [`abort_extra`](errors.md#custom-status-codes) of `get_app()` has a class for, such as `204` or `402`,
    which makes the call a `500`. For a status that is not an error, set it on the response and call
    `abort(response)`. For an error of your own, register a class in `abort_extra`. It is an error where
    the command reads `abort_extra` from the script, and a warning given the path of a webapp, where it
    cannot.
-   **`error-status`**. An error handler for a status that no error has, so it never runs: a redirect, a
    number written as Cylinder does not look for it, as in `.0404.py`, or a status with no class. Its level
    follows `abort-status`, for the same reason.
-   **`cache`**, a warning. A `Cache-Control` with `public`, `immutable`, or a `max-age` above `0` is set
    where an error [keeps it](errors.md#what-survives-an-abort): in a late hook that does not look at
    `response.status_code`, or in a page before an `abort()`. A browser or a proxy would then keep the
    error. Look at the status first, or set the header after the last `abort()`.
-   **`cookie`**, a warning. `set_cookie()` without `httponly`, `secure`, or `samesite`, all of which a
    [session cookie](composition.md#sessions) wants. A cookie that a script is meant to read needs no
    `httponly`: pass `httponly=False` to say so.

### URLs and names

-   **`placeholder`**, an error. Two placeholders in one directory, or one with the name of another
    parameter, so that a URL through it is a `500` before any hook runs. Give each directory one
    [placeholder](routing.md#placeholders), with a name of its own.
-   **`placeholder-str`**, a warning. `main()` compares the value of a placeholder with a number, or adds
    one to it. The value is a `str`, so `user_id == 7` is never true, and `page + 1` is a `500`. Convert it
    first, as `int(user_id)`, and `abort(404)` where it is no number.
-   **`shadowed`**, a warning. A hook or an error handler is named for one value of a placeholder, which
    makes that value a [name of its own](routing.md#placeholders): with `admin.hook.early.py` beside
    `{user_id}.page.get.py`, `/users/admin` is a `404`. Give the name a page of its own, or rename the
    hook. A directory or a file of that name is taken to be meant.
-   **`tree`**, a warning. A `.tree.` handler reads nothing of the path, neither `remainder` nor
    `request.path`, so it answers every URL beneath it alike. Ask for `remainder`, and `abort(404)` for the
    [paths that it does not serve](routing.md#paths-a-handler-does-not-serve). One that passes `request` to
    a function is taken to read the path there, and a section that is one answer, as a redirect, is meant.
-   **`remainder`**, a warning. A `.page.` handler asks for `remainder`, which is always empty there, since
    a `.page.` file serves its own path only. Name it `.tree.` to serve the paths beneath it.
-   **`index`**, a warning. A page is named `index`, as it would be elsewhere, so it serves `/docs/index`
    and not `/docs`. Cylinder has [no index files](routing.md#why-there-are-no-index-files): the page of
    `/docs` is `docs.page.get.py`, beside the directory `docs`.
-   **`inside`**, a warning. A handler file is in the directory that it is named for, as
    `users/users.page.get.py` is, so it answers `/users/users` and not `/users`. The files of a URL go
    beside its directory: the page of `/users` is `users.page.get.py`, next to the directory `users`, and
    the page of the site's root has the name of the webapp, next to the webapp's directory. A hook put
    inside its directory runs for that one deeper URL alone, so the section it was meant to guard is open,
    and the finding says so.
-   **`filename`**, a warning. A name that looks like a handler file or a placeholder and is not one, so
    that it never runs, or matches only itself: a copy such as `users.page.get.py.bak`, a hook named
    `.hook.middle.py`, a method in capitals, `{user-id}`, or a name that no URL can have. A handler file
    with no name at all, as `blog/page.get.py` or `api/404.py`, is one too, and the finding names the file
    that it is meant to be, such as `blog.page.get.py` beside the directory `blog`.
-   **`link`**. A symbolic link or a junction, which Cylinder
    [finds nothing through](static-files.md#what-is-never-served). It is an error for a handler file, which
    never runs, so a hook that is a link checks nothing. It is a warning for a directory or another file.

### Files among the pages

-   **`module`**, a warning. A Python file in the webapp's directory that no request runs, which is most
    often a module that handlers import. Keep it [beside the webapp](static-files.md#what-is-never-served):
    a handler imports it from there as easily, and no file server can come to send it. Beneath the one-line
    file server its source is already sent to whoever asks, and the finding says so. A file that a `.page.`
    file is named for, as `main.py` is beside `main.py.page.get.py`, is there to be served and is left out.
-   **`static`**, a warning. A one-line file server with no file or directory beside it to send, so every
    request to it is a `404`.
-   **`static-root`**, a warning. A one-line file server for the whole site, which sends every file of it
    that is not a handler file or hidden. Files for the browser are better in a
    [directory of their own](security.md#files).

### app_map()

-   **`app-map`**, an error. `app_map()` returns what a server cannot use: not two or three values, a
    directory that is none, a name that is no webapp in it, an extra with the name of one of Cylinder's
    parameters, or a webapp taken from the request. The last lets a client choose any webapp beside it, and
    is a `500` for a name that is none: look the host up in a table, as
    [Several sites from one process](routing.md#several-sites-from-one-process) does.

`app_map()` is also held to `parameter`, for a name that Cylinder does not pass it, and to `body`.

## An OpenAPI document

`--openapi` holds the webapp against an OpenAPI document, which is a JSON file. A placeholder is written in
a filename as OpenAPI writes it in a path, so the two are compared as they are:

```bash
cylinder check cylinder_main.py --openapi openapi.json
```

It adds its findings to the others:

```text
openapi.json: error: lists POST /api/refunds, which no page serves: a request for it is a 405 [openapi]
openapi.json: warning: POST /api/orders can answer with 409, which the document does not list for it [openapi-status]
webapps/shop/api/refunds.page.get.py: error: serves GET /api/refunds, which is not in openapi.json [openapi-unlisted]
```

-   **`openapi`**, an error. The document lists an operation that no page serves. It is looked up as a
    request is, so a `.default` page serves any method, a `.tree.` page serves the paths beneath it, and
    `GET` serves `HEAD`.
-   **`openapi-unlisted`**, an error. A page serves an operation that the document leaves out. The document
    is taken to cover the directory that all of its paths are in: where each is beneath `/api`, every
    `.page.` file beneath `/api` is looked for in it. A page that is the one-line file server is left out,
    as the document itself is when it is served that way. So are `.tree.` and `.default` pages, which have
    no one operation to list, and a page for a method that a document has no key for, such as `PURGE`.
    Where some pages are meant to stay out of the document, as a health check may be,
    `--ignore openapi-unlisted` leaves them out and keeps the rest.
-   **`openapi-parameter`**, a warning. The document gives a path parameter another name than the file
    does, as `{id}` for `{user_id}`.
-   **`openapi-status`**, a warning. A page answers with a status that its operation does not list. A
    status that the page aborts with or sets, or an error status that an early hook above it aborts with,
    is looked for in the responses of the operation. Only a status that is written as a number in that file
    is seen, and a range such as `4XX` and `default` count.

With a server at `/api`, the path `/orders` of the document is the URL `/api/orders`: the path of the first
server comes first, with each variable in its URL at its default value.

The schemas, the request bodies and the security schemes of the document are not compared with anything.
That takes a request, so it belongs in the [tests](testing.md).

## On every change

In CI, run the command after the tests. Its exit status fails the build on an error:

```bash
cylinder check cylinder_main.py --openapi my_webapps/webapp1/api/openapi.json
```

With [pre-commit](https://pre-commit.com), a hook that uses the `cylinder` of the project's own environment
checks the app with the Cylinder that serves it:

```yaml
repos:
    - repo: local
      hooks:
          - id: cylinder-check
            name: cylinder check
            entry: cylinder check cylinder_main.py
            language: system
            pass_filenames: false
```

## What it leaves to the tests

The command reads names and source. What only running the code would tell is for the tests:

-   **Values.** A status in a variable, a header, what a helper returns, and whether a branch is ever
    taken.
-   **Other modules.** What a handler imports is not read, so a check that a hook leaves to a module is not
    seen, and neither is an import that fails.
-   **A `main()` that is not a plain `def`.** One that is imported, assigned, or decorated is not judged,
    apart from the one-line file server. The calls of `abort()` and `set_cookie()` in its file still are.
-   **What the script decides as it runs.** A webapp from a table or from the environment, extras that a
    function builds, and an `abort_extra` that is not a dictionary written out. Hence `--extras`, and the
    warnings of `abort-status` and `error-status`.

So the command and the [tests](testing.md) share the work: it covers the mistakes that Cylinder's own rules
make possible, on every URL, and they cover what the app does.

## What is promised

The commands, their options, the exit statuses and the codes are part of
[what Cylinder promises](reference.md#what-is-promised). The sentences are not. A release with a new minor
number can add a finding, as a warning, and can make a check find more of what it already looks for.

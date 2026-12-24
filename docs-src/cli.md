# The cylinder command

Cylinder is installed with a command, `cylinder`, that says which files answer a request, and what in an
app is wrong:

```bash
cylinder explain GET /users/123
cylinder check
```

It reads the script that makes the app, the webapp's directories, its handler files, and the modules of the
app that they import. It imports none of them, runs none of them, writes nothing, and sends no request, so
it is safe to run at any time, by a person or by an [AI assistant](ai-assistants.md), even where the
packages that the app needs are not installed. It finds a request's files with the functions that find them
for a server, so it answers as a server would. `cylinder --version` prints the release it belongs to.

## How it finds the app

Run in a project's folder, the command reads `cylinder_main.py` there. Another script, or a webapp's path,
can come first: `cylinder check other/main.py`. From the `app_map()` that the script gives `get_app()`,
even one defined inside a `make_app()`, the command reads the webapp's directory and name, the keys of its
extras, and the statuses that `abort_extra` gives a class. A relative directory is taken from the script's
own directory. Where the script decides as it runs, as with a table of hostnames, give the webapp's path
and name its extras instead:

```bash
cylinder check my_webapps/webapp1 --extras config,db
```

The app's modules are looked for in the script's own directory, where Python finds them for the app. Given
a webapp's path, they are looked for in the directory that the command is run in. Packages that pip has
installed there are left out.

Given a path and no `--extras`, the command lists the names that it took to be extras. `--extras ""` says
that there are none.

## Which files answer a request

`cylinder explain <method> <url>` prints the files that run for a request, in the order they run. In the
[chat example](https://github.com/plasmacan/cylinder/tree/main/examples/chat):

```text
$ cylinder explain DELETE /api/admin/bans/42
DELETE /api/admin/bans/42

Runs, in this order:
  early hook  webapps/chat.hook.early.py                           main(request, response, abort)
  early hook  webapps/chat/api.hook.early.py                       main(request, response, abort)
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

Where no page serves the request, the page's line says what the answer is instead, such as a `405`. An
early hook above it may answer first, which the command cannot see. The URL can be a path or a whole URL.
In Git Bash on Windows, give a whole URL: Git Bash turns an argument that starts with a slash into a
Windows path.

## What is wrong in an app

`cylinder check` reads `app_map()`, every handler file that a URL can reach, and each module of the app
that one of them imports:

```text
$ cylinder check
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

The command exits with `1` when it finds an error, with `0` for warnings alone or nothing, and with `2` for
arguments that it cannot use. `--ignore cookie,shadowed` leaves those codes out.

## What it catches

An **error** is certain: a `500`, or a file that never runs. A **warning** is very likely a slip, and one
that is meant can be left out with `--ignore`.

### Handler files

-   **`syntax`**, an error. The file does not compile.
-   **`main`**, an error. Nothing in the file is named `main`.
-   **`parameter`**, an error. `main()` asks for a name that nothing passes it, which is usually a
    misspelling. A name that only some requests have takes a default value, and a file that may run only
    beneath the placeholder of that name gets a warning instead.
-   **`return`**, an error. `main()` can end without returning the response, a `str`, or `bytes`. Where
    that turns on what the source does not tell, it is a warning: once a loop ends, which one that returns
    or raises on its last turn never does, or where no case of a `match` is taken, which cannot happen
    where its cases cover every value.
-   **`state`**, a warning. The top of the file keeps a global, a cache, a list or dict that a function
    changes, or a class, all of which
    [start again on every request](handlers.md#what-belongs-at-the-top-of-a-handler-file). Keep it in a
    module.
-   **`exception`**, a warning. An early hook or a page asks for `e`, which is always `None` there.
-   **`async`**, an error. An `async def` is given to `call_on_close()`, or streamed as the body, where a
    plain function is needed.

### Code

These are looked for in the script that makes the app too, and in the app's modules.

-   **`undefined`**. A name that nothing in the file defines or imports: a misspelling, or a missing
    `import`. Also a variable that a function adds to, as `count += 1`, and never gives a value.
-   **`attribute`**. A name that `request`, `response`, a module of the app, the `cylinder` module, or a
    common module of Python does not have, such as `request.params` for `request.args`, `response.body` for
    `response.data`, or `json.parse()` for `json.loads()`. The modules of Python are those of the one that
    runs the command. A value of your own that is kept on `request` or `response` is reported too:
    [`g`](composition.md#the-g-object) is the place for it.
-   **`misuse`**. Something used as what it is not: `request.json()`, which is a value, or
    `request.get_json["name"]`, which is a method; `response.json`, which can only be read, given a value;
    a `response.status_code` or `response.data` given a tuple, a list, or a dict; arguments that a method
    of the two, `abort()`, a function at the top of the same file, or one of those modules does not take; a
    function that is tested and not called, as `if is_admin:`, which is always true; a `str` and a number
    put together, as in `"Total: " + len(items)` or `request.args.get("page", 1) + 1`; a text and values
    that do not fit it, as `"{} {}".format(name)`; or `items = items.sort()`, which is `None`. The keywords
    of `abort()` are looked at only where the script shows `abort_extra`.
-   **`abort-caught`**, a warning. An `except Exception:` around a call of `abort()`, which takes its `404`
    as well. Name the errors that are expected, call `abort()` after the `try`, or put
    `except HTTPException: raise` first. Also a `return` in a `finally`, which drops an `abort()` and any
    error.
-   **`no-effect`**, a warning. A line that does nothing: a comparison on its own, as
    `response.status_code == 404`, an error that is made and not raised, or a function that another of the
    same name replaces further down.
-   **`condition`**, a warning. A test that can only go one way, as `kind != "a" or kind != "b"`, one that
    an `if` above its `elif` has taken already, `is` with a text or a number, which can be false for an
    equal one, or a key that a dict has twice.
-   **`unreachable`**, a warning. Code that never runs, as it comes after a `return`, a `raise`, or an
    `abort()`. The other checks leave it out.
-   **`unused`**, a warning. A function sets a variable and never reads it, or a handler file or the script
    imports a name and never uses it. A name that starts with an underscore is left out, and so is a module
    of the app, which can be imported for what it does.
-   **`debugger`**, a warning. A `breakpoint()` or `pdb.set_trace()` that is left in, where the request
    stops until someone answers at the terminal of the server.
-   **`complexity`**, a warning. A function has a McCabe complexity of more than 15: one, and one more for
    each `if`, loop, `except`, and `case`. Its parts go into functions of a
    [module](large-applications.md#keep-handlers-thin).

### Requests and responses

-   **`number`**, a warning. `int()` or `float()` of a placeholder, or of a value from the query, a form, a
    cookie, or a header, where nothing takes the `ValueError` of one that is not a number. For a query,
    `request.args.get("page", 1, int)` does. A placeholder that an early hook asks for is taken to be
    checked there.
-   **`injection`**, a warning. A value from the request put into an SQL statement, a shell command, the
    path of a file, or `eval()`. One that is looked up with `in` first, or tested with a method such as
    `isdigit()` or `startswith()`, is left out.
-   **`timeout`**, a warning. A call of `urlopen()` or of `requests` with no `timeout`. When the other
    server does not answer, the request waits, and so does its thread.
-   **`method`**, a warning. An `if` for a method that the file is not run for, such as `POST` in a
    `.page.get.py`.
-   **`body`**. Code that runs before the page reads the request body without
    [opting in](handlers.md#when-a-hook-or-an-error-handler-needs-the-body). An error in `app_map()` and an
    early hook, and a warning in a late hook or an error handler.
-   **`answer`**, a warning. An early hook returns a body, puts one on the response, or sets a status of
    300 or more without `abort()`, so the page runs all the same.
-   **`redirect`**, an error. `abort()` with a redirect's status and no URL.
-   **`location`**, a warning. A redirect to a path that no page serves, such as one that ends in a slash.
-   **`open-redirect`**, a warning. A redirect to a location taken from the request, which
    [is checked first](errors.md#redirecting-to-a-url-from-the-request).
-   **`abort-status`**. `abort()` with a status that has no class, such as `204` or `402`. An error where
    the script shows `abort_extra`, and a warning given a webapp's path.
-   **`error-status`**. An error handler for a status that no error has, such as a redirect, or `.0404.py`.
    Its level follows `abort-status`.
-   **`cache`**, a warning. A `Cache-Control` that lets a response be stored, set where an error
    [keeps it](errors.md#what-survives-an-abort).
-   **`cookie`**, a warning. `set_cookie()` without `httponly`, `secure`, or `samesite`. A cookie that a
    script reads passes `httponly=False`.

### URLs and names

-   **`placeholder`**, an error. Two placeholders in one directory, or one with the name of another
    parameter.
-   **`placeholder-str`**, a warning. A placeholder's value used as a number: it is a `str`.
-   **`shadowed`**, a warning. A hook or an error handler named for one value of a placeholder, which makes
    that URL a `404`.
-   **`tree`**, a warning. A `.tree.` handler that reads neither `remainder` nor the path of `request`, and
    passes `request` to nothing, so it answers every path beneath it alike.
-   **`remainder`**. A `.page.` handler asks for `remainder`, which is always empty there, or a `.tree.`
    handler uses it as a `str`: it is a list of names, for `"/".join(remainder)`.
-   **`index`**, a warning. A page named `index`, which serves `/docs/index` and not `/docs`: Cylinder has
    [no index files](routing.md#why-there-are-no-index-files).
-   **`inside`**, a warning. A handler file in the directory that it is named for, as
    `users/users.page.get.py`, which answers `/users/users`. The files of `/users` go beside the directory.
-   **`filename`**, a warning. A name that looks like a handler file or a placeholder and is not one, such
    as `users.page.get.py.bak`, `{user-id}`, or `page.get.py` with no name before it.
-   **`link`**. A symbolic link, which Cylinder
    [finds nothing through](static-files.md#what-is-never-served). An error for a handler file, and a
    warning for anything else.

### Files among the pages

-   **`module`**, a warning. A Python file among the pages that no request runs. Modules go beside the
    webapp.
-   **`static`**, a warning. A one-line file server with nothing beside it to send.
-   **`static-root`**, a warning. A one-line file server for the whole site.

### app_map()

-   **`app-map`**, an error. `app_map()` can end without returning the webapp, a warning where that turns
    on a loop or a `match` as for `return`, or returns what a server cannot use: not two or three values, a
    directory or a webapp that is not there, an extra with the name of a parameter, or a webapp taken from
    the request.
-   **`shared`**, a warning. The script makes one `SimpleNamespace()` or SQLite connection at its top and
    gives it to every request as an extra. What one request sets on the first is there for the next, and
    the second works only in the thread that made it. Make it in `app_map()`. A namespace that the script
    fills itself, as with the settings of the app, is left out.

## An OpenAPI document

`--openapi` holds the app against an OpenAPI document in JSON, whose operations are looked up as requests
are. The path of its first server comes before each of its paths, and with no servers the paths are URLs as
written. The pages that it is held against are those in the deepest directory that all of its paths share,
and beneath it:

```bash
cylinder check --openapi openapi.json
```

```text
openapi.json: error: lists POST /api/refunds, which no page serves: a request for it is a 405 [openapi]
openapi.json: warning: POST /api/orders can answer with 409, which the document does not list for it [openapi-status]
webapps/shop/api/refunds.page.get.py: error: serves GET /api/refunds, which is not in openapi.json [openapi-unlisted]
```

-   **`openapi`**, an error. The document lists an operation that no page serves.
-   **`openapi-unlisted`**, an error. A page serves an operation that the document leaves out. `.tree.`,
    `.default`, and file-server pages are not counted. Ignore the code for pages that stay out on purpose,
    such as a health check.
-   **`openapi-parameter`**, a warning. The document names a path parameter otherwise than the file does.
-   **`openapi-status`**, a warning. A page answers with a status, or an early hook on its path aborts with
    an error, that its operation does not list. Only a status written as a number is seen. A hook's
    `abort()` counts for the methods that reach it: under `if request.method == "PUT":`, for `PUT` alone. A
    range such as `4XX`, or `default`, lists every status that it covers.

Schemas and request bodies are not compared: that is for the [tests](testing.md).

## On every change

Run `cylinder check` in CI after the tests, or as a [pre-commit](https://pre-commit.com) hook. Cylinder's
repository has one, which pre-commit installs with the command itself, at the release that `rev` names:

```yaml
repos:
    - repo: https://github.com/plasmacan/cylinder
      rev: v1.3.0
      hooks:
          - id: cylinder-check
```

It runs on every commit, and prints what it finds even when it passes: an error stops the commit, and a
warning does not. It reads the app's folders as they are, with files that git does not track yet, so
`SKIP=cylinder-check git commit` makes a commit without it while a new file is half written. To check
another script, or an OpenAPI document too, give the hook `args`, as `args: [--openapi, openapi.json]`.

pre-commit installs the hook for the Python that it runs on itself. Where the app needs a newer one, name
it, as `language_version: python3.14`, so that the app's files compile. Keep `rev` at the Cylinder that the
app requires, from v1.2.1 on, since the check finds files as that release does.

## What it leaves to the tests

The command reads source, so values, packages that are installed, and a `main()` that is not a plain `def`
are for the [tests](testing.md). Together they cover both Cylinder's rules and what the app does. A linter
such as [Ruff](https://docs.astral.sh/ruff/) looks for more in any Python file than the command does.

## What is promised

The commands, their options, the exit statuses, and the codes are part of
[what Cylinder promises](reference.md#what-is-promised), and the sentences are not. A release with a new
minor number can add a finding.

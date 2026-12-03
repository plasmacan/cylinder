# Cylinder

**A small WSGI web framework where the filesystem is the routing table.**

Cylinder is built on [Werkzeug](https://werkzeug.palletsprojects.com/) and adds one opinion: a URL is
handled by the file whose path matches it. To find the code behind `/foo/bar`, open `foo/bar`. There is no
route table to maintain, no decorators to hunt for, and no application object to learn.

```text
my_webapps
    |-- webapp1.page.get.py            GET /
    |-- /webapp1
        |-- /foo
            |-- bar.page.get.py        GET /foo/bar
            |-- bar.page.post.py       POST /foo/bar
        |-- assets.tree.get.py         GET /assets/logo.png, and every file beside it
        |-- /assets
            |-- logo.png
```

```python
# bar.page.get.py
def main(request, response):
    response.data = f"Hello from {request.path}"
    return response
```

That is a working page. Save the file and reload the browser; there is nothing to restart.

New here? Start with the [Quickstart](quickstart.md). It takes about five minutes.

## Why Cylinder

Most Python web frameworks ask you to choose. Microframeworks stay out of your way and leave every team to
invent its own project layout. Full stack frameworks give you a layout, along with layers and conventions
you may not want. Cylinder sits between them.

-   **Your project tree is your site map.** Anyone can see which URLs exist, and where their code lives,
    from a directory listing. A new teammate can find any page without asking.
-   **No magic.** A handler is a plain function that receives Werkzeug's own `request` and `response`.
    There is no application context, no thread-local globals, and nothing to subclass. What a handler
    depends on is written in its signature.
-   **No restart while you work.** Handler files are loaded when a request arrives, so an edit takes effect
    on the next request, with no file watcher or development mode. For the modules they import,
    [a reloading server](operations.md#restarting-automatically-during-development) restarts the app for
    you.
-   **Shared logic lives in the tree too.** Put an authentication check or a set of headers in one hook
    file and it applies to every page in that directory. Error pages work the same way.
-   **Small enough to read.** The framework is a single file with
    [less than 400 lines of code](https://github.com/plasmacan/cylinder/blob/main/src/cylinder.py). When
    you want to know what it does, you can read it.
-   **Nothing to outgrow.** Templates, databases, and sessions come from the libraries you already use, and
    you pass them to your handlers explicitly. Cylinder does not wrap them.

## It grows by adding files

"Small" describes the framework, not what you can build with it. The model is the one PHP made familiar: a
URL maps to the file that answers it. Very large applications have been built that way. Cylinder keeps the
model and passes every dependency in explicitly, where PHP reached for globals.

What makes a large codebase hard is needing to understand all of it to change any of it. Cylinder keeps
each page a separate, small problem:

-   **You can work out where any page's code is.** The handler for `/store/orders` is
    `store/orders.page.get.py`, in a project with ten pages or ten thousand. There are no decorators or URL
    configuration to trace.
-   **A change touches one small file.** A handler is one function, and its signature lists everything it
    uses. Reviewing a change to a page means reading that page.
-   **Nothing central grows.** Adding a page is adding a file. There is no route table or registration
    module that every feature edits and every merge collides in.
-   **Routing cost does not grow with the site.** Matching a request depends on how deep the URL is, not on
    how many pages exist.

[Large applications](large-applications.md) shows how to lay out a big project and where the limits are.

These properties help people, and they help AI coding assistants even more, because an assistant works with
limited context. See [AI assistants](ai-assistants.md).

## When Cylinder is a good fit

Cylinder suits anything that answers HTTP requests with pages or data: server-rendered sites, internal
tools, JSON APIs, and large applications made of all three. One process can serve several sites, each in
its own directory.

It is a WSGI framework, so its handlers are synchronous and it does not handle WebSockets itself. It can
[run under an ASGI server](deployment.md#running-under-an-asgi-server), mounted beside async code that
does. If you want async handlers throughout, or an ORM, an admin interface, and form handling built in, a
different framework will serve you better.

## A tour of the documentation

Each part of the documentation is a short page. This tour says what is in each one.

### Routing basics

How a URL finds its file. Read [Routing](routing.md) after the Quickstart.

(http-method-routing)=

**[Method files](routing.md#http-method-routing).** `bar.page.get.py` answers `GET`, `bar.page.post.py`
answers `POST`, and `bar.page.default.py` answers everything else. `HEAD` works without any code.

(static-files)=

**[Static files](static-files.md).** A file is sent only where a handler sends it, and Cylinder comes with
that handler: a one-line `assets.tree.get.py` serves every file under `/assets`. A file that lands anywhere
else in the tree by mistake is not public.

(dynamic-paths-dynamic-route-handling)=

**[Paths with dynamic parts](routing.md#dynamic-paths).** A name in braces stands for any value, so
`users/{user_id}.page.get.py` answers `/users/123` and is passed `user_id`. A `.tree.` handler answers for
a whole section. Every other handler serves its own path only, so a URL nobody wrote a page for is a `404`.

### Handlers

What a handler is given, and what it returns. See [Handlers](handlers.md) for the request and response
objects, the parameters a handler can ask for, and the two rules Cylinder enforces.

### Hooks

Code that runs before or after every handler in a directory. See [Hooks](hooks.md) for early and late
hooks, and for a worked authentication example.

### Error handling

How a request stops early, and what the client sees. See [Errors and redirects](errors.md).

(abort)=

**[`abort()`](errors.md#abort).** Stop a request with any HTTP status.

(redirects)=

**[Redirects](errors.md#redirects).** `abort(302, "/login")` sends the client elsewhere.

(exception-handlers)=

**[Custom error pages](errors.md#error-handler-files).** A file named `webapp1.404.py` builds every `404`
response for the site, and a file deeper in the tree can override it for one section.

### Application composition

How to give your handlers the things they need. See [Composing an application](composition.md).

(html-templates-and-jinja2)=

**[Jinja2 templates](composition.md#html-templates-and-jinja2).** Create the environment once and hand a
`render_template` function to your handlers.

(databases-sqlalchemy)=

**[SQLAlchemy](composition.md#databases-and-sqlalchemy).** Pass a session factory in the same way.

(sessions)=

**[Sessions](composition.md#sessions).** A complete server-side session in about thirty lines.

(configuration-and-environments)=

**[Configuration](composition.md#configuration-and-environments).** Configuration is ordinary Python,
including serving different sites for different hostnames.

There is also a page on [building a JSON API](json-apis.md), which puts routing, hooks, and error handlers
together, and one on [large applications](large-applications.md).

### Operations and development

Running, testing, and deploying. See [Testing](testing.md), [Operations](operations.md), and
[Deployment](deployment.md).

(testing)=

**[Testing](testing.md).** Every app has a test client, and it works with pytest.

(logging-configuration)=

**[Logging](operations.md#logging).** Every log record carries the request ID.

(streaming)=

**[Streaming](operations.md#streaming).** Send or receive a body in pieces.

(thread-safety)=

**[Thread safety](operations.md#thread-safety).** Share state between requests safely.

**[Deployment](deployment.md).** WSGI and ASGI servers, reverse proxies, more threads for requests that
wait, and a process for each core.

## Reference and project pages

-   [Reference](reference.md): every filename pattern, parameter, and option on one page
-   [Security](security.md): what to check before putting an app on the internet
-   [Changelog](changelog.md): what changed in each release
-   [Design notes](design.md): why the framework itself is written the way it is
-   [Contributing](general/contributing.md): how to work on Cylinder itself

## Using Cylinder with an AI coding assistant

Cylinder publishes a [skill file](https://plasmacan.github.io/cylinder/SKILL.md) that teaches an AI coding
assistant how to write Cylinder apps. [AI assistants](ai-assistants.md) explains what it is and how to
install it.

## About the project

Plasma is the nonprofit software foundation that supports the ongoing development of Cylinder.
[The Plasma Foundation Inc.](https://www.guidestar.org/profile/88-3345768) is a 501(c)(3) founded by
[Tier2 Technologies](http://tier2.tech/) to support software that benefits the world at large. Cylinder is
released under the [Apache License 2.0](https://github.com/plasmacan/cylinder/blob/main/LICENSE).

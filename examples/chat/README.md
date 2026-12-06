# A chat room

An example Cylinder app: a chat room whose messages arrive as
[server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events), kept in SQLite,
with an admin who bans names and addresses. It is small on purpose: `chatroom.py` holds what the handlers
share, and each handler is a few lines.

## Run it

```bash
pip install cylinder waitress jinja2
cd examples/chat
python cylinder_main.py
```

Open <http://127.0.0.1:8080>. The admin's page is at `/admin`, and the password is `admin` until you change
it there. The API's reference is at `/api`, where each endpoint can be tried. With `--dev`, Werkzeug's
server restarts whenever a module changes. An edited handler file needs no restart either way.

## Check it

```bash
cylinder check --openapi webapps/chat/api/openapi.json
```

The [`cylinder` command](https://plasmacan.github.io/cylinder/cli/) reads the app and the API's document,
and runs neither. It finds nothing wrong in them, and a test keeps it so.

## How the messages arrive

`api/chat/events.page.get.py` answers with a stream that does not end, which the page reads with
`EventSource`. The database is the record of what was said, and `Bell` in `chatroom.py` only says when to
look at it again: a handler that stores a message rings it, and each open stream then reads what is new. So
a stream that reconnects, which sends the id of the last message that it had, gets what it missed from the
same query.

Each open stream holds a thread while it waits, so Waitress runs with 500 threads, and serves some 500
people at once. A stream starts with a line that says nothing, because Waitress sends the headers, which
`EventSource` waits for, only with the first piece of the body. A ping every 15 seconds keeps a quiet
stream open through proxies, and lets the server learn that a client has gone: it learns that only when it
sends something.

While you are away from the tab, a message from someone else plays a chime, made in the page with the Web
Audio API, and the tab's title and icon blink with the number of new messages until you come back. The bell
in the header turns the chime off. A browser lets a page play sound only once you have clicked or typed in
it.

## Where each feature is used

| Cylinder feature                           | Where                                                           |
| ------------------------------------------ | --------------------------------------------------------------- |
| A page handler for each method             | `api/session.page.get.py`, `.post.py`, and `.delete.py`         |
| A placeholder                              | `api/admin/bans/{ban_id}.page.delete.py`                        |
| A tree handler, `remainder`, `static_file` | `static.tree.get.py`: a browser keeps `vendor/` a year          |
| Pre-compressed files                       | `static/vendor/*.br`, at Brotli's level 11                      |
| Early hooks                                | `chat.hook.early.py`, `api.hook.early.py`, and two under `api/` |
| Late hooks                                 | `chat.hook.late.py` and `api.hook.late.py`                      |
| Error handler files for each section       | `chat.404.py` and `chat.500.py`, and `api.500.py`               |
| `abort()` with a description or a redirect | the handlers, and `chat.hook.early.py`                          |
| `logger`, `request_id`, and `e`            | `api/session.page.post.py`, `chat.500.py`, `api.hook.late.py`   |
| Extra parameters, and `call_on_close()`    | `app_map()` in `cylinder_main.py`                               |
| Jinja2 templates                           | `templates/`, beside the webapps                                |
| Streaming a response                       | `api/chat/events.page.get.py`, and the admin's                  |
| Thread safety                              | `Bell`, in `chatroom.py`                                        |
| `get_app()`'s options, and the reloader    | `cylinder_main.py`                                              |
| A module-level `app`, behind a proxy       | `cylinder_main.py`, with `CHAT_PROXY`                           |
| `HEAD`, and a `405` with `Allow`           | nothing to write: try `HEAD /api/chat/events`                   |
| The test client, its logs, a lone handler  | `tests/chat_example_test.py`                                    |

Nothing here needs a `.default` handler, `abort(response)`, `abort_extra`, `request.stream`, the `g`
object, a hook that reads the body, or a second webapp, so they are not used.

## Security

`chat.hook.late.py` gives every response a strict Content-Security-Policy, with a nonce of its own for the
styles that UnoCSS writes, and the other headers that
[Mozilla's HTTP Observatory](https://developer.mozilla.org/en-US/observatory/) looks for. Scanned on
localhost, the app passes each of its tests but the two that need HTTPS, with the best result for the CSP.
A request with a body must say that it is JSON, which a form on another site cannot do, so no CSRF token is
needed: `api.hook.early.py` turns any other body away. The admin's session is kept on the server, in a
cookie that is `HttpOnly` and `SameSite=Strict`.

Behind a reverse proxy, which brings HTTPS:

-   Set `CHAT_PROXY` to the address that the proxy connects from, so that the app sees each visitor's own
    address, which bans need, and knows which requests came over HTTPS.
-   Set `CHAT_REQUEST_ID_HEADER` to a header that the proxy sets on every request, such as `X-Request-ID`.
-   Have the proxy send `http://` on to `https://`, and pass each event on as it comes: in nginx,
    `proxy_buffering off;` for the two streams.

## What a demo leaves out

-   **A name is not reserved.** Anyone can post as any name, and a ban on a name stops everyone who uses
    it. Banning an address stops a person who keeps changing names.
-   **Wrong passwords are not limited.** Each one is logged, with the address that it came from.
-   **The bell rings in one process.** A server that runs several processes, as Gunicorn with workers does,
    needs one that every process hears, such as PostgreSQL's `LISTEN` and `NOTIFY`.
-   **Swagger UI is large.** The API's reference loads 1.7 MB of script, 350 KB as it is sent, which is
    slow on a phone.

The files in `static/vendor` are UnoCSS 66.13.0, Alpine.js 3.17.5's CSP build, and Swagger UI 5.34.1,
compressed, with their licenses. The icons are Lucide's. They are served from the app itself, so that the
Content-Security-Policy names no other site.

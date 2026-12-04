"""A chat room, with server-sent events and an admin who bans names and addresses.

Run "python cylinder_main.py" and open http://127.0.0.1:8080. With --dev, the server restarts whenever a
module changes. A WSGI server can run the app on its own: "waitress-serve --threads=500 cylinder_main:app".

Behind a reverse proxy, set CHAT_PROXY to the address that it connects from, so that the app sees each
visitor's own address, which bans need, and CHAT_REQUEST_ID_HEADER to a header that it sets on every
request, such as X-Request-ID. CHAT_DATABASE is where the database is kept.
"""

import logging
import os
import secrets
import sqlite3
import sys
from pathlib import Path

import cylinder
import jinja2

from chatroom import Bell, Store, create_database

HERE = Path(__file__).parent
templates = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True)


def render_template(name, **values):
    return templates.get_template(name).render(**values)


def make_app(database):
    create_database(database)
    bell = Bell()

    def app_map(request, response):
        db = sqlite3.connect(database, isolation_level=None)  # each statement commits by itself
        response.call_on_close(db.close)  # once the last of the response is sent, a stream's too
        return (
            HERE / "webapps",
            "chat",
            {
                "store": Store(db),
                "bell": bell,
                "render_template": render_template,
                "nonce": secrets.token_urlsafe(16),  # for the Content-Security-Policy of this response
            },
        )

    header = os.environ.get("CHAT_REQUEST_ID_HEADER")
    return cylinder.get_app(app_map, log_level=logging.INFO, request_id_header=header)


app = make_app(os.environ.get("CHAT_DATABASE", HERE / "chat.sqlite3"))

if __name__ == "__main__":
    if "--dev" in sys.argv:
        from werkzeug.serving import run_simple

        # a thread for each request, since a stream holds one; handler files reload without a restart
        run_simple(
            "127.0.0.1", 8080, app, threaded=True, use_reloader=True, exclude_patterns=["*/webapps/*"]
        )
    else:
        import waitress

        proxy = os.environ.get("CHAT_PROXY")
        behind_proxy = {
            "trusted_proxy": proxy,
            "trusted_proxy_headers": "x-forwarded-for x-forwarded-proto",
        }
        # An open chat holds a thread and a connection while it waits for the next message, so this
        # serves some 500 people at once.
        waitress.serve(
            app,
            host="127.0.0.1",
            port=8080,
            threads=500,
            connection_limit=500,
            **(behind_proxy if proxy else {}),
        )

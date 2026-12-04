"""What the chat room's handlers share: its database, the bell that wakes its streams, and a helper."""

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import threading
from contextlib import closing

DEFAULT_PASSWORD = "admin"
HEARTBEAT = 15  # seconds between pings on a quiet stream
USERNAME = re.compile(r"[A-Za-z0-9_-]{2,20}")

SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL,
    ip TEXT NOT NULL,
    text TEXT NOT NULL,
    at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE TABLE IF NOT EXISTS bans (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    value TEXT NOT NULL COLLATE NOCASE,
    UNIQUE (kind, value)
);
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def create_database(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)


class Store:
    """The chat room's database, through the connection of one request."""

    def __init__(self, db):
        self.db = db
        db.row_factory = sqlite3.Row

    def rows(self, sql, params=()):
        return [dict(row) for row in self.db.execute(sql, params)]

    def add_message(self, username, ip, text):
        self.db.execute("INSERT INTO messages (username, ip, text) VALUES (?, ?, ?)", (username, ip, text))

    def messages(self, after, with_ip=False):
        """The newest 50 messages after the id after, oldest first."""
        columns = "id, username, text, at" + (", ip" if with_ip else "")
        newest = f"SELECT {columns} FROM messages WHERE id > ? ORDER BY id DESC LIMIT 50"
        return self.rows(f"SELECT * FROM ({newest}) ORDER BY id", (after,))

    def is_banned(self, kind, value):
        return bool(self.rows("SELECT 1 FROM bans WHERE kind = ? AND value = ?", (kind, value)))

    def bans(self):
        return self.rows("SELECT id, kind, value FROM bans ORDER BY id DESC")

    def ban(self, kind, value):
        self.db.execute("INSERT OR IGNORE INTO bans (kind, value) VALUES (?, ?)", (kind, value))

    def unban(self, ban_id):
        self.db.execute("DELETE FROM bans WHERE id = ?", (ban_id,))

    def password_is_default(self):
        return not self.rows("SELECT 1 FROM settings WHERE name = 'password'")

    def check_password(self, password):
        rows = self.rows("SELECT value FROM settings WHERE name = 'password'")
        if not rows:
            return hmac.compare_digest(password.encode(), DEFAULT_PASSWORD.encode())
        salt, digest = rows[0]["value"].split(":")
        return hmac.compare_digest(scrypt(password, bytes.fromhex(salt)), digest)

    def set_password(self, password):
        salt = secrets.token_bytes(16)
        value = f"{salt.hex()}:{scrypt(password, salt)}"
        self.db.execute("INSERT OR REPLACE INTO settings (name, value) VALUES ('password', ?)", (value,))

    def new_session(self):
        token = secrets.token_urlsafe(32)
        self.db.execute("INSERT INTO sessions (token) VALUES (?)", (token,))
        return token

    def has_session(self, token):
        return bool(self.rows("SELECT 1 FROM sessions WHERE token = ?", (token,)))

    def end_session(self, token):
        self.db.execute("DELETE FROM sessions WHERE token = ?", (token,))


def scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()


class Bell:
    """Wakes every open stream once a message has been stored."""

    def __init__(self):
        self.rings = 0
        self._rung = threading.Condition()

    def ring(self):
        with self._rung:
            self.rings += 1
            self._rung.notify_all()

    def wait(self, rings):
        """Wait until the bell rings again after rings rings, or for HEARTBEAT seconds. Return whether it rang."""
        with self._rung:
            return self._rung.wait_for(lambda: self.rings != rings, HEARTBEAT)


def stream(store, bell, last_event_id, with_ip=False):
    """Yield the messages after last_event_id as server-sent events, then each new one as it comes.

    The database is the record of what was said, and the bell only says when to look at it again, so a
    stream that reconnects with the Last-Event-ID header that EventSource sends gets what it missed. The
    pings keep a quiet stream open through proxies, and let the server learn that a client has gone,
    which it learns only when it sends something.
    """
    after = int(last_event_id) if re.fullmatch(r"[0-9]{1,18}", last_event_id or "") else 0
    # A WSGI server sends the headers with the first piece of the body, and EventSource opens once it has
    # them, so the stream says something before it waits for anything to say.
    yield ": open\n\n"
    while True:
        rings = bell.rings
        for message in store.messages(after, with_ip):
            after = message["id"]
            yield f"id: {after}\ndata: {json.dumps(message)}\n\n"
        if not bell.wait(rings):
            yield ": ping\n\n"


def fields(request, abort, *names):
    """The named fields of the request's JSON object, each a string, or a 400."""
    body = request.get_json()  # a 415 unless the request says that it is JSON
    if not isinstance(body, dict) or not all(isinstance(body.get(name), str) for name in names):
        abort(400, f"Send a JSON object with {' and '.join(names)}, each a string.")
    return [body[name] for name in names]

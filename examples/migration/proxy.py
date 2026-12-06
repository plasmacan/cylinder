"""Sends a request on to the old site, and its answer back: all that no page of Cylinder's serves yet."""

import functools
import http.client
from urllib.parse import quote, urlsplit
from wsgiref.util import is_hop_by_hop

from werkzeug.http import remove_entity_headers

# What a path may hold as it is, by RFC 3986. quote() writes anything else as %XX.
IN_A_PATH = "/:@!$&'()*+,;="
# what a client says of the proxies before it, which is said afresh here
FORWARDED = ("forwarded", "x-forwarded-for", "x-forwarded-proto", "x-forwarded-host")
# what the server in front of Cylinder writes into each answer itself, which the old site's would double
SERVERS_OWN = ("date", "server")


def connect(url):
    """Return a function that opens a connection to the old site, at a URL such as http://127.0.0.1:8081.

    An old site that takes more than 60 seconds to let it connect, or to send the next piece of an answer, is
    a 502. The URL is the old site's address alone: each request goes to the path that it has here, so a path
    of the old site's own would be lost.
    """
    parts = urlsplit(url)
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username or parts.password:
        # the URL is left out of the message, since a part of it can be a password
        raise ValueError("OLD_SITE is the address of the old site alone, such as http://127.0.0.1:8081")
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    opener = functools.partial(kind, parts.netloc, timeout=60)
    # made once now, which connects to nothing yet, so that a port that is no number is refused at start
    opener()
    return opener


def forward(request, response, abort, logger, old_site):
    """Ask the old site what the request asks, and answer with what it answers."""
    # request.path has its %XX decoded: a %3F in it is a ? again, which would start the query
    url = quote(request.path, safe=IN_A_PATH)
    if request.query_string:
        url += "?" + request.query_string.decode("latin-1")
    headers = http.client.HTTPMessage()  # headers in order, where a name can come more than once
    for name, value in for_the_next_hop(request.headers.items()):
        if name.lower() not in FORWARDED:
            headers[name] = value
    if request.remote_addr:  # which a server always gives, and the test client does not
        headers["X-Forwarded-For"] = request.remote_addr
    headers["X-Forwarded-Proto"] = request.scheme
    headers["X-Forwarded-Host"] = request.host
    # A body with a length is sent on as it comes, and is not held in memory, as an upload can be large. So
    # nothing before this reads it.
    body = request.stream if request.content_length else request.get_data() or None
    connection = old_site()
    try:
        # a redirect is not followed: it goes back to the browser
        connection.request(request.method, url, body=body, headers=headers)
        answer = connection.getresponse()
    except (OSError, http.client.HTTPException) as error:
        connection.close()
        logger.warning("The old site did not answer: %s", error)
        abort(502)
    # Anything else is the request's own, such as an upload that breaks off as it is sent on: the connection
    # is closed, and the error goes on as it would without the old site.
    except BaseException:
        connection.close()
        raise
    # The old site's headers, each of them, in place of those of the same name and of those that describe a
    # body, which is the old site's now. Cookies are added to any set before, such as a session's: both sides
    # can set one, and a page can set several.
    answered = for_the_next_hop(answer.getheaders())
    answered = [(name, value) for name, value in answered if name.lower() not in SERVERS_OWN]
    response.status_code = answer.status
    remove_entity_headers(response.headers, allowed=())
    for name in {name.lower() for name, _ in answered} - {"set-cookie"}:
        response.headers.remove(name)
    for name, value in answered:
        response.headers.add(name, value)
    # sent on as it comes, compressed if it was, and the connection is closed once the answer has been sent
    response.response = iter(lambda: answer.read1(65536), b"")
    response.call_on_close(connection.close)
    return response


def for_the_next_hop(pairs):
    """Return the headers that go on: none that is about one connection, by its name or as Connection names it."""
    pairs = list(pairs)
    named = {
        part.strip().lower()
        for name, value in pairs
        if name.lower() == "connection"
        for part in value.split(",")
    }
    return [
        (name, value) for name, value in pairs if not is_hop_by_hop(name) and name.lower() not in named
    ]

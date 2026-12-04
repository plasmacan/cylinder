"""Send a URL with a stray slash on to the page, so that /api/ opens /api."""

from urllib.parse import quote


def main(request, response, abort):
    tidy = "/" + "/".join(part for part in request.path.split("/") if part)
    if request.path != tidy:
        query = request.query_string.decode()
        abort(308, quote(tidy) + (f"?{query}" if query else ""))
    return response

"""A request with a body says that it is JSON, which a form on another site cannot do: see Security in the README."""


def main(request, response, abort):
    if request.method in ("POST", "PUT", "PATCH") and not request.is_json:
        abort(415, "Send JSON, with Content-Type: application/json.")
    return response

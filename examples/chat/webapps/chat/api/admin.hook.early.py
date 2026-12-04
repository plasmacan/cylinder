"""Everything under /api/admin needs the cookie of a signed-in admin."""


def main(request, response, abort, store):
    if not store.has_session(request.cookies.get("admin")):
        abort(401, "Sign in first.")
    return response

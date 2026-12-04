"""Sign out."""


def main(request, response, store):
    store.end_session(request.cookies.get("admin"))
    response.delete_cookie("admin", path="/api")
    response.status_code = 204
    return response

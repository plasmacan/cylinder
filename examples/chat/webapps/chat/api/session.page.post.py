"""Sign in as the admin."""

from chatroom import fields


def main(request, response, abort, logger, store):
    (password,) = fields(request, abort, "password")
    if not store.check_password(password):
        logger.warning("A wrong admin password from %s", request.remote_addr)
        abort(401, "That is not the password.")
    response.set_cookie(
        "admin",
        store.new_session(),
        path="/api",
        httponly=True,
        samesite="Strict",
        secure=request.is_secure,
    )
    response.status_code = 204
    return response

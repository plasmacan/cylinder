from chatroom import fields

SHORTEST = 8


def main(request, response, abort, logger, store):
    (password,) = fields(request, abort, "password")
    if len(password) < SHORTEST:
        abort(400, f"Choose a password of {SHORTEST} characters or more.")
    store.set_password(password)
    logger.info("The admin password was changed")
    response.status_code = 204
    return response

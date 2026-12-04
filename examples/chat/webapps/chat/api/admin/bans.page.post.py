from chatroom import fields


def main(request, response, abort, logger, store):
    kind, value = fields(request, abort, "kind", "value")
    value = value.strip()
    if kind not in ("username", "ip") or not value:
        abort(400, 'Ban a "username" or an "ip", and say which.')
    store.ban(kind, value)
    logger.info("Banned the %s %s", kind, value)
    response.status_code = 204
    return response

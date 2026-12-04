"""A banned address can neither read nor write."""


def main(request, response, abort, store):
    if store.is_banned("ip", request.remote_addr):
        abort(403, "This address is banned.")
    return response

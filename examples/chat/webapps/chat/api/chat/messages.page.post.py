from chatroom import USERNAME, fields

LONGEST = 500


def main(request, response, abort, store, bell):
    username, text = fields(request, abort, "username", "text")
    text = text.strip()
    if not USERNAME.fullmatch(username) or not 0 < len(text) <= LONGEST:
        abort(400, f"A name has 2 to 20 letters, digits, - or _, and a message 1 to {LONGEST} characters.")
    if store.is_banned("username", username):
        abort(403, "That name is banned.")
    store.add_message(username, request.remote_addr, text)
    bell.ring()
    response.status_code = 204
    return response

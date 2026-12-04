from chatroom import stream


def main(request, response, store, bell):
    response.mimetype = "text/event-stream"
    response.response = stream(store, bell, request.headers.get("Last-Event-ID"))
    return response

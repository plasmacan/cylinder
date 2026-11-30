from werkzeug.wrappers import Response


def main(request, response, init, g, logger, abort):
    return Response("a different response")

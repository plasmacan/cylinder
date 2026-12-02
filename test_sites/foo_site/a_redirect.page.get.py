def main(request, response, init, g, logger, abort):
    # redirect to google
    abort(307, "http://www.google.com/")

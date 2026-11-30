def main(request, response, init, logger, abort):
    # redirect to yahoo
    abort(307, "http://www.yahoo.com/")

def main(response, abort):
    response.headers["Location"] = "/wrong"
    abort(302, "/right")

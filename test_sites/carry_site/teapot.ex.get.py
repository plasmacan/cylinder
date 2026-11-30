def main(response, abort):
    response.headers["X-Page"] = "kept"
    abort(418)

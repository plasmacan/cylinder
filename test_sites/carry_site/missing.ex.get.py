def main(response, abort):
    response.headers["X-Page"] = "kept"
    response.set_cookie("second", "xyz")
    response.content_type = "application/json"
    response.data = "a body that will be thrown away"
    abort(404)

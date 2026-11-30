def main(response):
    response.headers["X-Early"] = "kept"
    response.set_cookie("session_id", "abc")
    return response

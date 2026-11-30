def main(response):
    response.headers["X-Page"] = "kept"
    return 1 / 0

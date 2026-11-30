def main(response):
    response.headers["Page"] = "only-default"
    response.data = "only-default body"
    return response

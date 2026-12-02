def main(response):
    response.headers["Page"] = "deep-get"
    response.data = "deep-get body"
    return response

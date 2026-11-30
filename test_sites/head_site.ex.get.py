def main(response):
    response.headers["Page"] = "root-get"
    response.data = "root-get body"
    return response

def main(response):
    response.headers["Page"] = "custom-get"
    response.data = "custom-get body"
    return response

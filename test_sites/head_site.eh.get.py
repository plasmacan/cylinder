def main(response):
    response.headers["Early-Hook"] = "get"
    return response

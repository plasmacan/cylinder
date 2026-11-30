def main(response):
    response.headers["Late-Hook"] = "get"
    return response

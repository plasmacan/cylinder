def main(response):
    response.headers["Late-Hook"] = "root"
    return response

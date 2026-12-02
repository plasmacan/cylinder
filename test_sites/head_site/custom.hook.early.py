def main(response):
    response.headers["Early-Hook"] = "custom"
    return response

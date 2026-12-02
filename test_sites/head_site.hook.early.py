def main(response):
    response.headers["Early-Hook"] = "root"
    return response

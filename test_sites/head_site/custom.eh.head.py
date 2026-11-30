def main(response):
    response.headers["Early-Hook"] = "head"
    return response

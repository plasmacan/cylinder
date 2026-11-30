def main(response):
    response.headers["Page"] = "both-default"
    response.data = "both-default body"
    return response

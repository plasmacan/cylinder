def main(response):
    response.headers["Page"] = "both-get"
    response.data = "both-get body"
    return response

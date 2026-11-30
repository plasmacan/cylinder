def main(response):
    response.headers["Page"] = "custom-head"
    response.data = "custom-head body"
    return response

def main(response):
    response.headers["Site-404-Handler"] = "ran"
    return response

def main(response):
    response.headers["Early-Hook"] = "ran"
    return "from early hook"

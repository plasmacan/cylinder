def main(req, response):
    response.data = req.path
    return response

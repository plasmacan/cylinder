def main(request, response, init, g, logger, e):
    response.data = str(e)
    return response

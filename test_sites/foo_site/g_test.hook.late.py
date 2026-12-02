def main(request, response, init, g, logger):
    response.data = str(g)
    return response

def main(request, response, init, g, logger):
    response.data = "custom method blarg"
    return response

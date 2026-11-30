def main(request, response, init, g, logger):

    response.data = "this will abort in late_hook"
    return response

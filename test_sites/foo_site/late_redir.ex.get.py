def main(request, response, init, g, logger):

    response.data = "this will redirect in late_hook"
    return response

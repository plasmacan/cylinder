def main(request, response, init, g, logger):
    response.headers["late_hook"] = "alright"
    return response

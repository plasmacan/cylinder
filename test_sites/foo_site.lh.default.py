def main(request, response, init, g, logger):
    response.headers["late_hook"] = "good"
    assert request.shallow == False
    return response

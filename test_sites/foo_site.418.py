def main(request, e, init, g, logger):
    response = e.get_response()
    return str(response.data.decode("utf-8"))

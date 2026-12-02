def main(request, response, init, g, logger):
    g.early = "early hook executed"
    return response

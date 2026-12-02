def main(request, response, init, g, logger):
    # even if a late hook is broken, the 500 handler should still work
    1 / 0
    return response

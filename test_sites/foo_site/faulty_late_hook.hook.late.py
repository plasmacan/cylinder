def main(request, response, init, g, logger):
    # a hook runs for every method, and one that treats a method differently checks for it
    if request.method == "PUT":
        return {"not": "a response"}
    # even if a late hook is broken, the 500 handler should still work
    1 / 0
    return response

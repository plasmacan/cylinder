def main(response, e):
    response.data = repr(e)
    return response

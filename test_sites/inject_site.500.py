def main(response, e):
    response.data = str(e.original_exception)
    return response

from src.cylinder import static_file


def main(request, response, abort):
    response = static_file(request, response, abort)
    if request.path.endswith(".gz"):
        # send the archive as it is stored, so that the browser saves it unchanged
        response.content_type = "application/gzip"
        del response.headers["Content-Encoding"]
    return response

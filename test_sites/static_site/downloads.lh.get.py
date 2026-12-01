def main(request, response):
    # 200, 206 and 304 are the answers that describe the file; anything else is an error or a redirect
    if request.path.endswith(".gz") and response.status_code in (200, 206, 304):
        # send the archive as it is stored, so that the browser saves it unchanged
        response.content_type = "application/gzip"
        del response.headers["Content-Encoding"]
    return response

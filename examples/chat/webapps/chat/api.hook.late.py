"""An error from the API is JSON, and nothing that it sends is kept in a cache."""

import json
from http import HTTPStatus

from werkzeug.exceptions import HTTPException


def main(response, e):
    # as the HTML page of a 404 for a URL that nothing serves; api.500.py writes its own JSON
    is_error = isinstance(e, HTTPException) and e.code >= HTTPStatus.BAD_REQUEST
    if is_error and response.mimetype != "application/json":
        response.mimetype = "application/json"
        response.set_data(json.dumps({"error": e.description}))
    response.headers["Cache-Control"] = "no-store"
    return response

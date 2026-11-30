import json


def main(response, remainder):
    response.data = json.dumps({"error_handler_saw": remainder})
    return response

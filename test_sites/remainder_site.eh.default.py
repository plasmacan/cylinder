import json


def main(response, remainder):
    response.headers["Early-Hook-Remainder"] = json.dumps(remainder)
    return response

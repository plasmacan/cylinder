import json


def main(response, remainder):
    response.headers["Late-Hook-Remainder"] = json.dumps(remainder)
    return response

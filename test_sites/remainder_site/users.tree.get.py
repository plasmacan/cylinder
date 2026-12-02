import json


def main(response, remainder):
    response.data = json.dumps(remainder)
    return response

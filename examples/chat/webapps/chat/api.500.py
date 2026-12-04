import json


def main(response, request_id):
    response.mimetype = "application/json"
    return json.dumps({"error": f"Something went wrong. To report it, quote {request_id}."})

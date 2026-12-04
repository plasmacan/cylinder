import json


def main(request, response, store):
    response.mimetype = "application/json"
    return json.dumps({"admin": store.has_session(request.cookies.get("admin"))})

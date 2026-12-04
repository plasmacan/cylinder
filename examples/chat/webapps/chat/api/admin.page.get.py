import json


def main(response, store):
    response.mimetype = "application/json"
    return json.dumps({"default_password": store.password_is_default(), "bans": store.bans()})

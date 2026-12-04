"""The API's reference: Swagger UI, reading api/openapi.json."""


def main(response, render_template):
    response.mimetype = "text/html"
    return render_template("api.html")

def main(response, render_template, nonce, request_id):
    response.mimetype = "text/html"
    text = f"Something went wrong on our side. To report it, quote {request_id}."
    return render_template("error.html", nonce=nonce, title="Sorry", text=text)

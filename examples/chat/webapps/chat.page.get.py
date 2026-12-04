def main(response, render_template, nonce):
    response.mimetype = "text/html"
    return render_template("chat.html", nonce=nonce)

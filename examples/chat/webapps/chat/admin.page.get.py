def main(response, render_template, nonce):
    response.mimetype = "text/html"
    return render_template("admin.html", nonce=nonce)

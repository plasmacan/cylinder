def main(response, render_template, nonce):
    response.mimetype = "text/html"
    return render_template(
        "error.html", nonce=nonce, title="Nothing here", text="There is no page at this address."
    )

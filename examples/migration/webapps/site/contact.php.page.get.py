"""The contact page, moved from PHP. Its form still posts to the old site, which sends the visitor back here."""


def main(request, response, render):
    return render(response, "contact.html", sent="sent" in request.args)

"""Stands in for the PHP site that is moving to Cylinder, so that the example runs without PHP.

Run "python old_site.py", and it answers at http://127.0.0.1:8081, where Cylinder sends what it does not
serve yet. A PHP site of your own can take its place there, or set OLD_SITE to where it is.
"""

from werkzeug.utils import redirect
from werkzeug.wrappers import Request, Response

PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>{title}</title>
<body style="font-family: Times, serif; background: #ffc; color: #000">
<p><a href="/">Home</a> | <a href="/about.php">About</a> | <a href="/news/">News</a> |
<a href="/contact.php">Contact</a></p>
<h1>{title}</h1>
<p>{text}</p>
<hr>
<p><small>Served by the old site</small></p>
"""
PAGES = {
    "/": ("Acme Widgets", "Welcome to our home on the web!"),
    "/about.php": ("About us", "Making widgets since 1999."),
    "/news/": ("News", "Our new website is coming soon."),
}
# what the contact form has sent, which the PHP site would mail
messages = []


@Request.application
def app(request):
    if request.method == "POST" and request.path == "/contact.php":
        messages.append(request.form.get("message", ""))
        return redirect("/contact.php?sent=1", 303)
    if request.path not in PAGES:
        return Response(
            PAGE.format(title="Not found", text="There is no such page."), 404, mimetype="text/html"
        )
    title, text = PAGES[request.path]
    response = Response(PAGE.format(title=title, text=text), mimetype="text/html")
    if request.path == "/":
        response.set_cookie("PHPSESSID", "1")
        response.set_cookie("seen", "1")
    return response


if __name__ == "__main__":
    from werkzeug.serving import run_simple

    run_simple("127.0.0.1", 8081, app)

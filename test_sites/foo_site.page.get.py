def main(request, response, init, g, logger, render_template, abort):
    # This is the entry point for the root of the website. It is an "ex" file and not a "tree" file, so
    # it serves "/" and nothing below it: a URL that no more specific file matches is a 404.
    response.data = render_template("hello.html", name="Chris")
    response.content_type = "text/HTML; charset=utf-8"
    assert init.foo == "bar"
    return response

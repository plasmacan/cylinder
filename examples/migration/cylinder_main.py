"""A site that is moving from PHP to Cylinder a page at a time.

Run "python old_site.py", which stands in for the PHP site, then "python cylinder_main.py", and open
http://127.0.0.1:8080. A page that has a file in webapps is Cylinder's, and every other request goes on to
the old site, at OLD_SITE: http://127.0.0.1:8081 unless it is set.
"""

import logging
import os
from pathlib import Path

import cylinder
import jinja2

from proxy import connect

HERE = Path(__file__).parent
templates = jinja2.Environment(loader=jinja2.FileSystemLoader(HERE / "templates"), autoescape=True)
# The headers that Mozilla's HTTP Observatory looks for. The pages that have moved use the site's own
# stylesheet and nothing else, and post only to the site. The old site's pages keep their own headers.
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; "
    "base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


def render(response, name, **values):
    response.mimetype = "text/html"
    response.data = templates.get_template(name).render(**values)
    response.headers.update(HEADERS)
    return response


def make_app(old_site):
    def app_map(request):
        return HERE / "webapps", "site", {"old_site": old_site, "render": render}

    return cylinder.get_app(app_map, log_level=logging.INFO)


app = make_app(connect(os.environ.get("OLD_SITE", "http://127.0.0.1:8081")))

if __name__ == "__main__":
    import waitress

    waitress.serve(app, host="127.0.0.1", port=8080)

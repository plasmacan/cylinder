"""Sends on the URLs that Cylinder serves in no spelling, such as the old site's /news/."""

from proxy import forward


def main(request, response, abort, logger, old_site):
    # A URL with a slash at the end, or a slash too many, is answered as one that no page serves, and no
    # page handler sees it. The hooks on its way still run.
    tidy = "/" + "/".join(part for part in request.path.split("/") if part)
    if request.path != tidy:
        request.shallow = False  # the old site gets the body too
        abort(forward(request, response, abort, logger, old_site))
    return response

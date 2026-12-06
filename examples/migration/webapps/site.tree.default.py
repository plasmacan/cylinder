"""Every request that no page here serves yet is the old site's, whatever its method."""

from proxy import forward


def main(request, response, abort, logger, old_site):
    return forward(request, response, abort, logger, old_site)

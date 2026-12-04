"""The pages' files. A file in vendor/ has its version in its name, so a browser may keep it a year."""

from cylinder import static_file


def main(request, response, abort, remainder):
    static_file(request, response, abort)
    if remainder[:1] == ["vendor"]:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return response

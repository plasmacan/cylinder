"""Strict security headers on every response, error pages and redirects too."""

# Scripts and styles from this site, or inline with the nonce of the response; nothing from anywhere else.
POLICY = (
    "default-src 'none'; script-src 'self' 'nonce-{0}'; style-src 'self' 'nonce-{0}'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)


def main(request, response, nonce):
    response.headers.update(
        {
            "Content-Security-Policy": POLICY.format(nonce),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
        }
    )
    if request.is_secure:
        response.headers["Strict-Transport-Security"] = "max-age=63072000"
    return response

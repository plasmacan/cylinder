"""The site that the benchmark measures: a quick page and two that wait, as a WSGI app and as an ASGI app.

serve.sh serves it under Waitress with "python cylinder_main.py PORT N", under Gunicorn with
"gunicorn cylinder_main:app", and under Uvicorn with "uvicorn cylinder_main:asgi_app". WAIT, in seconds, is
how long the two waiting pages wait.
"""

import logging
import sys
from pathlib import Path

import cylinder

HERE = Path(__file__).parent


def app_map(request):
    return HERE / "webapps", "site"


# At WARNING, no line is logged for each request
app = cylinder.get_app(app_map, log_level=logging.WARNING)
asgi_app = cylinder.get_asgi_app(app_map, log_level=logging.WARNING)

if __name__ == "__main__":
    import waitress

    # A Waitress thread holds a request until it has been answered, so the server has a thread for each of N
    # requests at once, and 50 more
    port, n = int(sys.argv[1]), int(sys.argv[2])
    waitress.serve(
        app,
        host="127.0.0.1",
        port=port,
        threads=n + 50,
        connection_limit=n + 500,
        backlog=4096,
        asyncore_use_poll=True,
    )

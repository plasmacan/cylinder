"""The same pages in Flask, under Waitress or Gunicorn, and in Starlette, under Uvicorn, to compare.

serve.sh serves Flask with "python others.py PORT N" or "gunicorn others:flask_app", with the threads
that Cylinder gets, and Starlette with "uvicorn others:starlette_app", with THREADS threads for its plain
functions.
"""

import asyncio
import contextlib
import os
import sys
import time

import anyio.to_thread
from flask import Flask
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route

WAIT = float(os.environ["WAIT"])

flask_app = Flask(__name__)


@flask_app.get("/ping")
def flask_ping():
    return "pong"


@flask_app.get("/wait_sync")
def flask_wait_sync():
    time.sleep(WAIT)
    return "done"


def ping(request):
    return PlainTextResponse("pong")


def wait_sync(request):
    time.sleep(WAIT)
    return PlainTextResponse("done")


async def wait_async(request):
    await asyncio.sleep(WAIT)
    return PlainTextResponse("done")


@contextlib.asynccontextmanager
async def lifespan(app):
    # Starlette runs a plain function on a pool of 40 threads unless it is given more
    anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ["THREADS"])
    yield


starlette_app = Starlette(
    routes=[
        Route("/ping", ping),
        Route("/wait_sync", wait_sync),
        Route("/wait_async", wait_async),
    ],
    lifespan=lifespan,
)

if __name__ == "__main__":
    import waitress

    port, n = int(sys.argv[1]), int(sys.argv[2])
    waitress.serve(
        flask_app,
        host="127.0.0.1",
        port=port,
        threads=n + 50,
        connection_limit=n + 500,
        backlog=4096,
        asyncore_use_poll=True,
    )

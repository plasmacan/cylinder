#!/usr/bin/env bash
# Start the server of one mode, in place of this script, so that its process ID is this script's.
#
#     bash serve.sh MODE PORT N
#
# Under Waitress and Gunicorn, and for Starlette's plain functions, the server has a thread for each of N
# requests at once, and 50 more.
set -u
mode="$1"
port="$2"
n="$3"
case "$mode" in
    waitress) exec python cylinder_main.py "$port" "$n" ;;
    flask-waitress) exec python others.py "$port" "$n" ;;
    gunicorn | flask-gunicorn)
        app=cylinder_main:app
        [[ "$mode" = flask-* ]] && app=others:flask_app
        # Gunicorn keeps a connection alive only while fewer than worker-connections minus threads are
        # idle, so it gets room for every connection to be idle at once
        exec python -m gunicorn "$app" --bind "127.0.0.1:$port" --workers 1 --worker-class gthread \
            --threads $((n + 50)) --worker-connections $((2 * n + 500)) --backlog 4096 --log-level warning ;;
    asgi-*) exec python -m uvicorn cylinder_main:asgi_app --port "$port" --backlog 4096 --log-level warning \
        --no-access-log ;;
    starlette-*) THREADS=$((n + 50)) exec python -m uvicorn others:starlette_app --port "$port" --backlog 4096 \
        --log-level warning --no-access-log ;;
    *) echo "no mode $mode" >&2; exit 2 ;;
esac

#!/usr/bin/env bash
# Hold N requests at once to a page that waits, in each mode, and save what h2load, hey, and ps report.
#
#     bash concurrency.sh N [N ...]
#
# h2load sends the N requests, 1,000 a second, each on a connection of its own, and waits for every answer.
# The page waits 10 seconds longer than it takes to send them all, so that all of them wait at once. Three
# seconds after the last is sent, ps reads the server's memory and threads, and hey times 100 requests to
# /ping, one after another, each on a new connection. Each run's output goes to
# results/concurrency/MODE-N.txt. MODES picks some of the modes, as MODES="waitress gunicorn".
set -u
ulimit -n "$(ulimit -Hn)"
cd "$(dirname "$0")"
MODES="${MODES:-waitress gunicorn asgi-async asgi-sync flask-waitress flask-gunicorn starlette-async starlette-sync}"
mkdir -p results/concurrency
port=8800
for n in "$@"; do
    export WAIT=$((n / 1000 + 10))
    for mode in $MODES; do
        port=$((port + 1))
        out="results/concurrency/$mode-$n"
        bash serve.sh "$mode" "$port" "$n" > "$out.log" 2>&1 &
        server=$!
        for _ in $(seq 600); do
            (: > "/dev/tcp/127.0.0.1/$port") 2> /dev/null && break
            sleep 0.2
        done
        measured=$server
        if [[ "$mode" = *gunicorn ]]; then
            # Gunicorn's first process starts a worker that answers the requests, so measure the worker
            for _ in $(seq 50); do
                measured=$(pgrep -P "$server") && break
                sleep 0.2
            done
        fi
        path=/wait_sync
        [[ "$mode" = *-async ]] && path=/wait_async
        url="http://127.0.0.1:$port"
        {
            echo "== wait"
            echo "$WAIT"
            hey -n 20 -c 1 "$url/ping" > /dev/null  # the first request loads the handler file
            echo "== ps, none waiting"
            ps -o rss=,nlwp= -p "$measured"
            echo "== hey, none waiting"
            hey -n 100 -c 1 -disable-keepalive "$url/ping"
            h2load --h1 -t 4 -c "$n" -n "$n" -r 100 --rate-period 100ms "$url$path" > "$out.h2load" &
            h2load=$!
            sleep $((n / 1000 + 3))
            echo "== ps, all waiting"
            ps -o rss=,nlwp= -p "$measured"
            echo "== hey, all waiting"
            hey -n 100 -c 1 -disable-keepalive -t 30 "$url/ping"
            wait "$h2load"
            echo "== h2load"
            cat "$out.h2load"
        } > "$out.txt" 2>&1
        rm "$out.h2load"
        kill "$server" 2> /dev/null
        wait "$server" 2> /dev/null
        sleep 2
    done
done

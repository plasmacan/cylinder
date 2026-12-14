# Benchmark: many requests at once

How many requests one Cylinder process holds at once while each one waits, under Waitress and Gunicorn with
`get_app()` and under Uvicorn with `get_asgi_app()`, and how quickly it answers another request meanwhile,
beside Flask and Starlette doing the same. Standard tools do the measuring: `h2load` and `hey`, with `ps`
for memory. [Benchmarks](https://plasmacan.github.io/cylinder/benchmarks/) has the results and what they
show.

## Run it

On Linux:

```bash
sudo apt install nghttp2-client hey
pip install cylinder waitress gunicorn "uvicorn[standard]" flask starlette
cd examples/benchmark
bash concurrency.sh 1000 10000
python table.py results
```

`concurrency.sh` takes the numbers of requests to hold at once. Each run takes about 2 seconds for every
1,000 requests, and 15 more. `MODES` runs some of the modes, such as
`MODES="waitress asgi-async" bash concurrency.sh ...`, and Cylinder alone needs neither Flask nor
Starlette.

## How it works

| File                                  | What it does                                                  |
| ------------------------------------- | ------------------------------------------------------------- |
| `concurrency.sh`                      | Holds requests at once with `h2load`, times others with `hey` |
| `serve.sh`                            | Starts the server of one mode                                 |
| `table.py`                            | Prints what the tools saved in `results` as the page's tables |
| `cylinder_main.py`                    | The site, as a WSGI app and as an ASGI app                    |
| `others.py`                           | The same pages in Flask and in Starlette                      |
| `webapps/site/ping.page.get.py`       | The quick page                                                |
| `webapps/site/wait_sync.page.get.py`  | A plain page that calls `time.sleep()`                        |
| `webapps/site/wait_async.page.get.py` | An async page that awaits `asyncio.sleep()`                   |

| Mode              | Server                                    | The page that waits |
| ----------------- | ----------------------------------------- | ------------------- |
| `waitress`        | Cylinder's `get_app()` under Waitress     | Plain               |
| `gunicorn`        | Cylinder's `get_app()` under Gunicorn     | Plain               |
| `asgi-async`      | Cylinder's `get_asgi_app()` under Uvicorn | Async               |
| `asgi-sync`       | Cylinder's `get_asgi_app()` under Uvicorn | Plain               |
| `flask-waitress`  | Flask under Waitress                      | Plain               |
| `flask-gunicorn`  | Flask under Gunicorn                      | Plain               |
| `starlette-async` | Starlette under Uvicorn                   | Async               |
| `starlette-sync`  | Starlette under Uvicorn                   | Plain               |

`concurrency.sh` has `h2load` send the requests to the page that waits, 1,000 a second, each on a
connection of its own, and wait for every answer. The page waits 10 seconds longer than it takes to send
them all, so that all of them wait at once. Three seconds after the last is sent, `ps` reads the server's
memory and threads, and `hey` times 100 requests to `/ping`, one after another, each on a new connection.

Waitress and Gunicorn get a thread for each request at once, and 50 more. A thread of theirs holds a
request until it has been answered, so with fewer, the rest would wait for a thread. Gunicorn runs one
worker process, which is the one that `ps` reads. Starlette runs a plain function on a pool of 40 threads
unless it is given more, and it is given the same number.

The machine sets limits of its own:

-   **Threads.** Each waiting request holds a thread in every mode but `starlette-async`, and Linux caps
    the threads of a control group. On the machine of the published results the cap was 37,769, as
    `systemctl show -p DefaultTasksMax` reports.
-   **Ports.** `h2load` connects from one address, which has about 28,000 ports to connect from unless
    `sudo sysctl net.ipv4.ip_local_port_range="10000 65535"` gives it more. The servers listen below 10000.
-   **Open files.** `concurrency.sh` raises the limit to the most that the system allows.
-   **New connections.** Sent faster than 1,000 a second, 20,000 connections overflowed the kernel's queue
    of half-open ones, and some were reset. `dmesg` says so with "Possible SYN flooding".

## Check it

```bash
cylinder check
```

The [`cylinder` command](https://plasmacan.github.io/cylinder/cli/) finds nothing wrong, and a test keeps
it so. The tests of the example are in the repository's `tests/benchmark_example_test.py`.

# Benchmarks

How many waiting requests one process holds, and how fast it answers a quick request meanwhile: Cylinder
beside Flask under Waitress and Gunicorn, and beside Starlette under Uvicorn. The
[benchmark example](https://github.com/plasmacan/cylinder/tree/main/examples/benchmark) has the scripts.

## The test

-   [`h2load`](https://nghttp2.org/documentation/h2load-howto.html) sends N requests to a page that waits,
    1,000 a second, each on its own connection. The page waits 10 seconds longer than sending them all
    takes, so all N wait at once.
-   While they wait, [`hey`](https://github.com/rakyll/hey) times 100 requests to a page that answers at
    once, each on a new connection, and `ps` reads the server's memory.
-   Under Uvicorn, the page that waits is async in one run, awaiting `asyncio.sleep()`, and plain in
    another, calling `time.sleep()`. Elsewhere it is plain.
-   Waitress and Gunicorn have a thread for every waiting request, and 50 more. So does Starlette's pool
    for plain pages.

It ran in December 2026 on an 8-core AMD Ryzen 7 7840HS in Ubuntu 24.04 under WSL 2, with Python 3.13,
Cylinder 1.2.1, Waitress 3.0.2, Gunicorn 27.0.1, Uvicorn 0.55, Flask 3.1.3 and Starlette 1.10.0.

## Results

Every mode answered every request with 1,000 and 10,000 waiting. With 30,000, Waitress answered 23,893 for
Cylinder and 24,914 for Flask, and the others answered all. The better figure of each pair is in bold.

### A quick request while they wait

The median and the slowest of 100, in milliseconds:

| Server               | Framework |             1,000 |            10,000 |              30,000 |
| -------------------- | --------- | ----------------: | ----------------: | ------------------: |
| Waitress             | Cylinder  |     1.1 / **2.7** |  **6.8** / 13,412 |         18 / 27,004 |
|                      | Flask     |     **0.8** / 4.8 |    12 / **9,866** | **14** / **22,251** |
| Gunicorn             | Cylinder  |     **0.5** / 2.4 |     0.6 / **1.5** |        8.1 / **11** |
|                      | Flask     |     0.7 / **2.0** |     **0.5** / 1.9 |        **7.0** / 21 |
| Uvicorn, async pages | Cylinder  |         0.8 / 1.7 |         0.9 / 1.7 |           9.6 / 451 |
|                      | Starlette | **0.5** / **1.6** | **0.5** / **1.5** |    **6.9** / **13** |
| Uvicorn, plain pages | Cylinder  |     0.9 / **1.5** |     0.9 / **2.2** |             12 / 50 |
|                      | Starlette |     **0.5** / 2.2 |     **0.6** / 2.9 |    **7.3** / **15** |

With none waiting, every median was 0.5 to 0.9 ms. With 30,000, `hey` took 7 to 10 ms to open each
connection, which is most of that column's medians.

### Memory

The server's memory with all of them waiting, in MB, and what each waiting request added. Gunicorn ran one
worker, and these are its figures: the process that starts it adds 25 MB.

| Server               | Framework |  1,000 |  10,000 |    30,000 |      Each |
| -------------------- | --------- | -----: | ------: | --------: | --------: |
| Waitress             | Cylinder  | **63** |     332 |       796 |     26 KB |
|                      | Flask     |     66 | **322** |   **781** | **25 KB** |
| Gunicorn             | Cylinder  | **67** |     401 |     1,143 |     38 KB |
|                      | Flask     |     69 | **365** | **1,026** | **34 KB** |
| Uvicorn, async pages | Cylinder  |     77 |     456 |     1,276 |     42 KB |
|                      | Starlette | **56** | **191** |   **491** | **15 KB** |
| Uvicorn, plain pages | Cylinder  | **80** |     477 |     1,362 |     45 KB |
|                      | Starlette |     82 | **455** | **1,285** | **42 KB** |

## What it shows

-   **Under Waitress, the server is the limit, not the framework.** Waitress checks every open connection
    in a Python loop, so Cylinder and Flask slowed alike as connections grew. Gunicorn hands each
    connection to a thread and watches only the idle ones.
-   **Under ASGI, a quick request costs Cylinder about 0.35 ms more than Starlette**, because each request
    gets a thread of its own. The [design notes](design.md#one-core-for-wsgi-and-asgi) say why.
-   **That thread is most of a waiting request's memory**, 42 to 45 KB, async page or not. Starlette's
    async pages need no thread and take 15 KB.
-   **Cylinder did better under Gunicorn than under Uvicorn:** 38 KB and 0.5 ms, against 42 to 45 KB and
    0.8 to 0.9 ms.
-   **Plain pages hold as many requests as async ones.** Cylinder sets no limit, where Starlette runs 40
    plain functions at once unless told otherwise. [Threads](async.md#threads) says how to set one.

The [example's README](https://github.com/plasmacan/cylinder/tree/main/examples/benchmark) says how to run
the test on another machine.

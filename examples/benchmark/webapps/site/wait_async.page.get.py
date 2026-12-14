import asyncio
import os

WAIT = float(os.environ["WAIT"])


async def main(response):
    await asyncio.sleep(WAIT)
    return "done"

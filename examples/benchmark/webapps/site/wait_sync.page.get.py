import os
import time

WAIT = float(os.environ["WAIT"])


def main(response):
    time.sleep(WAIT)
    return "done"

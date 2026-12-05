import argparse
import logging
import threading

import uvicorn

from .store import initialize
from .worker import run_one


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    initialize()
    stopping = threading.Event()

    def loop():
        while not stopping.is_set():
            if not run_one():
                stopping.wait(0.8)

    worker = threading.Thread(target=loop, name="incident-worker", daemon=True)
    worker.start()
    try:
        uvicorn.run("backend.api:app", host="127.0.0.1", port=args.port)
    finally:
        stopping.set()
        worker.join(timeout=5)


if __name__ == "__main__":
    main()

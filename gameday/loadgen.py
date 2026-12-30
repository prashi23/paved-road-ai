"""Steady traffic from inside the cluster, counted from the user's side.

Sends requests at a fixed rate whether or not earlier ones have finished, with a new connection each
time, so a slow or missing pod shows up as failures and not as less traffic. Prints one JSON line per
second. Standard library only: it runs in the service's own image.
"""

import http.client
import json
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

TIMEOUT_S = 2.0
SLOW_S = 0.5


def request(host: str, port: int) -> str:
    """ok, slow, http_5xx, http_other, or no_response (refused, reset or timed out)."""
    start = time.monotonic()
    conn = http.client.HTTPConnection(host, port, timeout=TIMEOUT_S)
    try:
        conn.request("GET", "/")
        response = conn.getresponse()
        response.read()
    except (OSError, http.client.HTTPException):
        return "no_response"
    finally:
        conn.close()
    if response.status >= 500:
        return "http_5xx"
    if response.status != 200:
        return "http_other"
    return "slow" if time.monotonic() - start > SLOW_S else "ok"


def run(host: str, port: int, rps: int, seconds: float = float("inf"), out=sys.stdout) -> None:
    buckets: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    lock = threading.Lock()

    def one(second: int) -> None:
        result = request(host, port)
        with lock:
            buckets[second][result] += 1

    def flush(before: float) -> None:
        with lock:
            for second in sorted(s for s in buckets if s < before):
                print(json.dumps({"t": second, **buckets.pop(second)}), file=out, flush=True)

    start = time.time()
    sent = 0
    with ThreadPoolExecutor(max_workers=max(16, int(rps * TIMEOUT_S * 2))) as pool:
        while time.time() - start < seconds:
            pool.submit(one, int(time.time()))
            sent += 1
            if sent % rps == 0:
                flush(time.time() - TIMEOUT_S - 2)   # requests from those seconds have finished
            time.sleep(max(0.0, start + sent / rps - time.time()))
    flush(float("inf"))


if __name__ == "__main__":
    run(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]))

"""Shared test helpers — retry order placement on 429 so cross-file suite runs don't flake."""
import re
import time
import requests

_WAIT_RE = re.compile(r"wait (\d+)s")


def post_order_with_retry(url: str, payload: dict, *, headers: dict = None,
                          cookies: dict = None, timeout: int = 20,
                          retries: int = 3) -> requests.Response:
    """POST an order; on 429 (per-user cooldown or rate-limit) wait the quoted delay and retry."""
    r = requests.post(url, headers=headers, cookies=cookies, json=payload, timeout=timeout)
    for _ in range(retries):
        if r.status_code != 429:
            return r
        m = _WAIT_RE.search(r.text)
        time.sleep(int(m.group(1)) + 2 if m else 62)
        r = requests.post(url, headers=headers, cookies=cookies, json=payload, timeout=timeout)
    return r

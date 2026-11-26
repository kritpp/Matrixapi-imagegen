"""Bounded recovery for downloading an already generated image (GET only)."""

from pathlib import Path
import queue
import shutil
import tempfile
import threading
import time
import urllib.error


def download(request, destination: Path, timeout, opener, validate, error_type,
             max_bytes, header_bytes, hedge_after=5.0):
    """Keep the same URL/proxy; start at most one extra GET after a stall.

    A successful complete transfer wins. Do not wait for a slow losing socket,
    repeat an image POST, change proxy settings, resize, or re-encode the image.
    Worker-owned temporary files are removed when bounded sockets return.
    """
    if request.get_method() != "GET":
        raise error_type("Image download recovery accepts GET requests only")
    deadline = time.monotonic() + timeout
    events = queue.Queue()
    stopped = threading.Event()
    publish_lock = threading.Lock()

    def worker():
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or stopped.is_set():
                return
            with opener(request, timeout=min(30, remaining)) as response:
                content_type = response.headers.get("Content-Type", "")
                length = response.headers.get("Content-Length", "").strip()
                if length.isdigit() and int(length) > max_bytes:
                    raise error_type("Generated image exceeds the 512 MB delivery limit")
                with tempfile.TemporaryFile() as temporary:
                    total, header = 0, b""
                    read = getattr(response, "read1", response.read)
                    while not stopped.is_set():
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Image download deadline exceeded")
                        chunk = read(64 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > max_bytes:
                            raise error_type("Generated image exceeds the 512 MB delivery limit")
                        if len(header) < header_bytes:
                            header += chunk[:header_bytes - len(header)]
                        temporary.write(chunk)
                    if stopped.is_set():
                        return
                    if not total or length.isdigit() and total != int(length):
                        raise error_type("Generated image download is empty or incomplete; no image request was repeated")
                    validate(header, content_type)
                    with publish_lock:
                        if stopped.is_set():
                            return
                        temporary.seek(0)
                        with destination.open("wb") as output:
                            shutil.copyfileobj(temporary, output, 1024 * 1024)
                        stopped.set()
                        events.put((True, (header, content_type)))
        except Exception as exc:
            events.put((False, exc))

    def start():
        threading.Thread(target=worker, daemon=True,
                         name="matrixapi-image-download").start()

    start()
    attempts, failures = 1, 0
    next_attempt = time.monotonic() + min(hedge_after, timeout)
    last_error = None
    try:
        while True:
            now = time.monotonic()
            if now >= deadline:
                raise error_type("Image download timed out; original task is retained, no image request was repeated")
            if attempts == 1 and now >= next_attempt:
                start()
                attempts = 2
            wait = deadline - now
            if attempts == 1:
                wait = min(wait, max(0, next_attempt - now))
            try:
                ok, value = events.get(timeout=wait)
            except queue.Empty:
                continue
            if ok:
                return value
            failures += 1
            last_error = value
            # A terminal 4xx URL response should not create another download.
            if attempts == 1 and isinstance(value, urllib.error.HTTPError) and 400 <= value.code < 500:
                raise error_type(f"Unable to download generated image (HTTP {value.code}); original task retained")
            if attempts == 1:
                start()
                attempts = 2
            if failures == attempts:
                # Do not leak signed result URLs or credentials in exception text.
                raise error_type(f"Unable to download generated image ({type(last_error).__name__}); original task retained, no image request was repeated")
    finally:
        with publish_lock:
            stopped.set()

import io
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/Matrixapi-imagegen/scripts'))
from image_download import download


class Response(io.BytesIO):
    def __init__(self, payload, length=None):
        super().__init__(payload)
        self.headers = {'Content-Type': 'image/png', 'Content-Length': str(length if length is not None else len(payload))}


class DownloadRecoveryTests(unittest.TestCase):
    payload = b'PNG' + bytes(range(256)) * 100

    def run_download(self, opener, timeout=1):
        def validate(header, _content_type):
            if not header.startswith(b'PNG'):
                raise ValueError('not an image')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'result.part'
            value = download(urllib.request.Request('https://images.invalid/result?signature=secret'),
                             path, timeout, opener, validate, RuntimeError, 100000, 100,
                             hedge_after=.04)
            self.assertEqual(self.payload, path.read_bytes())
            return value

    def test_fast_download_has_one_get_and_exact_bytes(self):
        calls = []
        def opener(request, **kw):
            calls.append(request.get_method())
            return Response(self.payload)
        self.run_download(opener)
        self.assertEqual(['GET'], calls)

    def test_stalled_first_get_does_not_delay_ready_second(self):
        release, exited = threading.Event(), threading.Event()
        calls = []
        lock = threading.Lock()
        def opener(request, **kw):
            with lock:
                calls.append(request.get_method())
                first = len(calls) == 1
            if first:
                release.wait(2)
                exited.set()
            return Response(self.payload)
        try:
            start = time.monotonic()
            self.run_download(opener)
            self.assertLess(time.monotonic() - start, .5)
            self.assertEqual(['GET', 'GET'], calls)
            self.assertFalse(exited.is_set())
        finally:
            release.set()
            self.assertTrue(exited.wait(1))

    def test_invalid_backup_keeps_original_download(self):
        calls = []
        def opener(request, **kw):
            calls.append(request.get_method())
            if len(calls) == 1:
                time.sleep(.12)
                return Response(self.payload)
            return Response(b'<html>error</html>')
        self.run_download(opener)
        self.assertEqual(['GET', 'GET'], calls)

    def test_both_fail_bounded_and_signed_url_not_exposed(self):
        calls = []
        def opener(request, **kw):
            calls.append(request.get_method())
            raise urllib.error.URLError('signature=secret')
        with self.assertRaises(RuntimeError) as error:
            self.run_download(opener)
        self.assertNotIn('secret', str(error.exception))
        self.assertEqual(['GET', 'GET'], calls)

    def test_terminal_403_is_not_retried(self):
        calls = []
        def opener(request, **kw):
            calls.append(request.get_method())
            raise urllib.error.HTTPError(request.full_url, 403, 'expired', {}, None)
        with self.assertRaises(RuntimeError):
            self.run_download(opener)
        self.assertEqual(['GET'], calls)

    def test_truncated_response_cannot_win(self):
        calls = []
        def opener(request, **kw):
            calls.append(request.get_method())
            return Response(self.payload[:100], len(self.payload)) if len(calls) == 1 else Response(self.payload)
        self.run_download(opener)
        self.assertEqual(2, len(calls))

    def test_no_paid_post_allowed(self):
        with self.assertRaises(RuntimeError):
            download(urllib.request.Request('https://images.invalid', data=b'{}'), Path('unused'),
                     1, lambda *_: self.fail('must not submit'), None, RuntimeError, 100, 10)

    def test_slow_body_hedged_without_waiting_for_original(self):
        release = threading.Event()
        calls = []
        class SlowResponse(Response):
            def read1(self, n):
                release.wait(2)
                return super().read1(n)
        def opener(*args, **kw):
            calls.append(1)
            return SlowResponse(self.payload) if len(calls) == 1 else Response(self.payload)
        try:
            start = time.monotonic()
            self.run_download(opener)
            self.assertLess(time.monotonic() - start, .5)
            self.assertEqual(2, len(calls))
        finally:
            release.set()


if __name__ == '__main__':
    unittest.main()

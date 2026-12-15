"""Request-local observation for low-throughput, resumable downloads."""
from time import monotonic

from tools.pipeline_status import download_event

_WINDOW = 120
_SLOW = 8192
_TAIL_GRACE = 4 * _WINDOW


def body_chunks(response, identity):
    """Avoid waiting for 64 KiB on a slow socket, even if the peer never goes idle."""
    from requests import ConnectionError
    from urllib3.exceptions import HTTPError
    from urllib3.response import HTTPResponse

    raw = getattr(response, "raw", None)
    if identity and isinstance(raw, HTTPResponse) and callable(getattr(raw, "read1", None)):
        try:
            while chunk := raw.read1(65536):
                yield chunk
        except HTTPError as error:
            raise ConnectionError() from error
    else:
        yield from response.iter_content(chunk_size=65536)


class DownloadWatch:
    """No background thread, extra HTTP attempts or planner steps."""

    def __init__(self, offset, total, resumable):
        self.total = total
        self.resumable = resumable and total is not None
        self.start = self.reported = monotonic()
        self.offset = offset
        self.slow_windows = 0
        self.tail_deadline = None
        download_event(offset, total)

    def too_slow(self, received):
        now = monotonic()
        if now - self.reported >= 15:
            self.reported = now
            download_event(received, self.total)
        elapsed = now - self.start
        if not self.resumable or elapsed < _WINDOW:
            return False

        # Require consecutive slow windows. A brief stall or an imminent
        # completion should never spend the single source-recovery attempt.
        speed = (received - self.offset) / elapsed
        self.start, self.offset = now, received
        self.slow_windows = self.slow_windows + 1 if speed < _SLOW else 0
        left = self.total - received
        if self.slow_windows < 2 or left <= speed * _WINDOW:
            return False
        # A validated stream in its last quarter may finish more quickly
        # than reopening a remote archive. Only grant this once per request,
        # and only while the observed rate still predicts a bounded finish.
        if received * 4 >= self.total * 3 and speed >= _SLOW / 4:
            if self.tail_deadline is None:
                self.tail_deadline = now + _TAIL_GRACE
            if now < self.tail_deadline and left <= speed * (self.tail_deadline - now + _WINDOW):
                return False
        return True

"""Request-local observation for low-throughput, resumable downloads."""
from time import monotonic

from tools.pipeline_status import download_event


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
        download_event(offset, total)

    def too_slow(self, received):
        now = monotonic()
        if now - self.reported >= 15:
            self.reported = now
            download_event(received, self.total)
        elapsed = now - self.start
        if not self.resumable or elapsed < 120:
            return False

        # Require consecutive slow windows. A brief stall or an imminent
        # completion should never spend the single source-recovery attempt.
        speed = (received - self.offset) / elapsed
        self.start, self.offset = now, received
        self.slow_windows = self.slow_windows + 1 if speed < 8192 else 0
        return self.slow_windows >= 2 and self.total - received > speed * 120

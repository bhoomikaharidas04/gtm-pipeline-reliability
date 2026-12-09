
import logging
import random
import time

log = logging.getLogger('gtm.retry')


class TransientError(Exception):
    """Temporary failure worth retrying (rate limit, timeout, 5xx)."""

    def __init__(self, message: str, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(Exception):
    """Failure that retrying will not fix (bad data, 4xx)."""


def with_retry(
    func,
    max_attempts: int = 5,
    base_delay: float = 1.0,
    sleep=time.sleep
):
    for attempt in range(1, max_attempts + 1):
        try:
            return func()

        except TransientError as err:
            if attempt == max_attempts:
                raise

            delay = err.retry_after or base_delay * 2 ** (attempt - 1)
            delay += random.uniform(0, delay * 0.1)  # jitter

            log.warning(
                'attempt %d/%d failed (%s); retrying in %.1fs',
                attempt,
                max_attempts,
                err,
                delay
            )

            sleep(delay)

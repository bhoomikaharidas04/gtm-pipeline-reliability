
import pytest

from gtm.retry import PermanentError, TransientError, with_retry


def no_sleep(seconds):
    pass


def test_recovers_after_transient_failures():
    calls = {'n': 0}

    def flaky():
        calls['n'] += 1

        if calls['n'] < 3:
            raise TransientError('429')

        return 'ok'

    assert with_retry(flaky, sleep=no_sleep) == 'ok'
    assert calls['n'] == 3


def test_gives_up_after_max_attempts():
    calls = {'n': 0}

    def always_fails():
        calls['n'] += 1
        raise TransientError('500')

    with pytest.raises(TransientError):
        with_retry(
            always_fails,
            max_attempts=4,
            sleep=no_sleep
        )

    assert calls['n'] == 4


def test_permanent_errors_are_not_retried():
    calls = {'n': 0}

    def bad_data():
        calls['n'] += 1
        raise PermanentError('400')

    with pytest.raises(PermanentError):
        with_retry(bad_data, sleep=no_sleep)

    assert calls['n'] == 1


def test_backoff_delays_roughly_double():
    delays = []

    def always_fails():
        raise TransientError('500')

    with pytest.raises(TransientError):
        with_retry(
            always_fails,
            max_attempts=4,
            base_delay=1.0,
            sleep=delays.append
        )

    assert len(delays) == 3
    assert 1.0 <= delays[0] <= 1.2
    assert 2.0 <= delays[1] <= 2.4
    assert 4.0 <= delays[2] <= 4.8

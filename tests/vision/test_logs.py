import io
import logging

import pytest
from secondlook_vision.logs import LOGGER_NAME, configure_logging

MESSAGE = "loaded room references: refs_version=0 rooms=0 vectors=0"


@pytest.fixture
def clean_logging():
    """The container's state: no handlers anywhere, no levels set. Restored afterwards."""
    root = logging.getLogger()
    package = logging.getLogger(LOGGER_NAME)
    saved = (root.handlers[:], root.level, package.handlers[:], package.level)
    root.handlers.clear()
    root.setLevel(logging.WARNING)
    package.handlers.clear()
    package.setLevel(logging.NOTSET)
    yield package
    root.handlers[:], package.handlers[:] = saved[0], saved[2]
    root.setLevel(saved[1])
    package.setLevel(saved[3])


def test_worker_info_line_is_dropped_without_setup(clean_logging):
    # The bug in #172: nothing handles INFO, so the line never reaches the container log.
    assert not logging.getLogger("secondlook_vision.worker").isEnabledFor(logging.INFO)


def test_worker_info_line_is_emitted_after_setup(clean_logging):
    stream = io.StringIO()
    configure_logging(stream)

    logging.getLogger("secondlook_vision.worker").info(MESSAGE)

    assert stream.getvalue().strip().endswith(f"[secondlook_vision.worker] {MESSAGE}")
    assert stream.getvalue().startswith("INFO ")


def test_setup_twice_keeps_one_handler_and_warnings_still_show(clean_logging):
    stream = io.StringIO()
    configure_logging(stream)
    configure_logging(stream)

    assert len(clean_logging.handlers) == 1
    logging.getLogger("secondlook_vision.worker").warning("reason=stale_refs")
    assert stream.getvalue().count("reason=stale_refs") == 1


def test_existing_handler_and_level_are_kept(clean_logging):
    existing = logging.NullHandler()
    clean_logging.addHandler(existing)
    clean_logging.setLevel(logging.ERROR)

    configure_logging(io.StringIO())

    assert clean_logging.handlers == [existing]
    assert clean_logging.level == logging.ERROR

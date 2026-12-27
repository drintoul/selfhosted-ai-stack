import logging

import pytest


@pytest.fixture(autouse=True)
def reset_root_logging_after_test():
    yield
    root = logging.getLogger()
    for handler in root.handlers:
        handler.close()
    root.handlers.clear()

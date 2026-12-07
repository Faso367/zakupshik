from copy import deepcopy

import pytest

from e2e.stand import Stand, open_stand


@pytest.fixture(scope="session")
def _live_stand():
    with open_stand() as running:
        yield running


@pytest.fixture(scope="session")
def base_url(_live_stand: Stand) -> str:
    return _live_stand.base_url


@pytest.fixture(autouse=True)
def stand(_live_stand: Stand) -> Stand:
    _live_stand.reset()
    return _live_stand


@pytest.fixture
def demo_data(stand: Stand) -> dict:
    return deepcopy(stand.data)

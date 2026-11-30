import pytest

from dream_memory_store.config import paths


@pytest.fixture
def home(tmp_path):
    return paths(tmp_path / "dms")

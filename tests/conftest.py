import pytest

from app.data_store import reset_data


@pytest.fixture(autouse=True)
def clean_working_data_and_action_log():
    """Give every test the original synthetic data and an empty action log."""
    reset_data()
    yield
    reset_data()

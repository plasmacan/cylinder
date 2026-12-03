import logging
from types import SimpleNamespace

import pytest

import cylinder


def _client_for(site_name):
    """Return a client for one of the sites kept in test_sites."""

    def app_map_func(request):
        return "test_sites", site_name

    return cylinder.get_app(app_map_func, log_level=logging.DEBUG).test_client()


@pytest.fixture()
def remainder_site_client():
    return _client_for("remainder_site")


@pytest.fixture()
def head_site_client():
    return _client_for("head_site")


@pytest.fixture()
def static_site_client():
    return _client_for("static_site")


@pytest.fixture()
def inject_site_client():
    return _client_for("inject_site")


@pytest.fixture()
def return_site_client():
    return _client_for("return_site")


@pytest.fixture()
def carry_site_client():
    return _client_for("carry_site")


@pytest.fixture()
def close_site(caplog):
    """A client whose app_map registers a call_on_close callback, plus the list that callback appends to."""
    closed = []

    def app_map_func(request, response):
        response.call_on_close(lambda: closed.append(request.path))
        return "test_sites", "close_site"

    app = cylinder.get_app(app_map_func, log_level=logging.DEBUG, log_handler=caplog.handler)
    return SimpleNamespace(client=app.test_client(), closed=closed)

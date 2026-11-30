import logging

import jinja2
import pytest

from src import cylinder
from test_sites import init as inittest
from types import SimpleNamespace

jinja_env = jinja2.Environment(
    loader=jinja2.FileSystemLoader("test_sites/templates"),
    auto_reload=True,
    autoescape=jinja2.select_autoescape(),
)


def render_template(template_name, **context):
    t = jinja_env.get_template(template_name)
    return t.render(context)


def foo_site_extras():
    """Return the extra parameters that the foo_site handlers ask for, with a fresh g for each request."""
    return {"init": inittest, "render_template": render_template, 'g': SimpleNamespace()}


@pytest.fixture()
def foo_site_app():
    def app_map_func(request):
        return "test_sites", "foo_site", foo_site_extras()

    app = cylinder.get_app(app_map_func, logging.DEBUG)
    app.wait_for_logs = True
    # other setup can go here

    return app

    # clean up / reset resources here


@pytest.fixture()
def no_hook_fail_site_app():
    def app_map_func(request):
        return (
            "test_sites",
            "no_hook_fail_site",
            {"init": inittest, "render_template": render_template},
        )

    app = cylinder.get_app(app_map_func, logging.DEBUG)
    app.wait_for_logs = True
    return app


@pytest.fixture()
def foo_site_client(foo_site_app):
    return foo_site_app.test_client()


@pytest.fixture()
def minimum_site_client(caplog):

    def app_map_func(request):
        return (
            "test_sites",
            "minimum_site",
            {"init": inittest, "render_template": render_template},
        )

    minimum_site_app = cylinder.get_app(app_map_func, logging.DEBUG)

    return minimum_site_app.test_client()


@pytest.fixture()
def no_hook_fail_site_client(
    no_hook_fail_site_app,
):
    return no_hook_fail_site_app.test_client()


@pytest.fixture()
def remainder_site_client():
    def app_map_func(request):
        return "test_sites", "remainder_site"

    return cylinder.get_app(app_map_func, logging.DEBUG).test_client()


@pytest.fixture()
def head_site_client():
    def app_map_func(request):
        return "test_sites", "head_site"

    return cylinder.get_app(app_map_func, logging.DEBUG).test_client()


@pytest.fixture()
def close_site(caplog):
    """A client whose app_map registers a call_on_close callback, plus the list that callback appends to."""
    closed = []

    def app_map_func(request, response):
        response.call_on_close(lambda: closed.append(request.path))
        return "test_sites", "close_site"

    app = cylinder.get_app(app_map_func, logging.DEBUG, log_handler=caplog.handler)
    return SimpleNamespace(client=app.test_client(), closed=closed)


def _client_for(site_dir, site_name):
    def app_map_func(request):
        return site_dir, site_name

    return cylinder.get_app(app_map_func, logging.DEBUG).test_client()


@pytest.fixture()
def static_site_client():
    return _client_for("test_sites", "static_site")


@pytest.fixture()
def inject_site_client():
    return _client_for("test_sites", "inject_site")


@pytest.fixture()
def unnormalized_site_dir_client():
    return _client_for("test_sites/../test_sites", "remainder_site")


@pytest.fixture()
def return_site_client():
    return _client_for("test_sites", "return_site")


@pytest.fixture()
def carry_site_client():
    return _client_for("test_sites", "carry_site")

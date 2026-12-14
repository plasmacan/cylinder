"""The site in examples/benchmark: the pages that the benchmark requests, under either app."""

import sys
from pathlib import Path

import pytest

import cylinder_cli

EXAMPLE = Path(__file__).parent.parent / "examples" / "benchmark"


@pytest.fixture()
def example(protocol, monkeypatch):
    """The example's cylinder_main, with pages that do not wait, and its app made by the protocol's get_app()."""
    monkeypatch.setenv("WAIT", "0")
    monkeypatch.syspath_prepend(str(EXAMPLE))
    # the other examples have a cylinder_main of their own
    monkeypatch.delitem(sys.modules, "cylinder_main", raising=False)
    import cylinder_main

    return cylinder_main


@pytest.mark.parametrize(
    ("path", "body"),
    [("/ping", "pong"), ("/wait_sync", "done"), ("/wait_async", "done")],
)
def test_each_page_answers(example, path, body):
    response = example.app.test_client().get(path)

    assert (response.status_code, response.text) == (200, body)


def test_the_command_finds_nothing_wrong(monkeypatch, capsys):
    monkeypatch.chdir(EXAMPLE)

    assert cylinder_cli.main(["check"]) == 0
    assert capsys.readouterr().out.endswith("Found nothing wrong.\n")

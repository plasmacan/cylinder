import ast
import pathlib

import pytest

# the framework, and the two files of the cylinder command beside it
SOURCES = sorted((pathlib.Path(__file__).parent.parent / "src").glob("*.py"))
MAX_EXECUTABLE_LINES = 1000


def executable_lines(source):
    """Return the lines that a statement starts on, as coverage counts them: a docstring is not one."""
    return {
        node.lineno
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.stmt)
        and not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str))
    }


def test_executable_lines_are_counted_once_for_each_statement_and_not_for_docstrings_or_comments():
    source = '"""The module."""\n# a comment\nx = (\n    1\n)\n\ndef f():\n    """The function."""\n    return x\n'

    assert executable_lines(source) == {3, 7, 9}


def test_every_source_file_is_held_to_the_limit():
    assert [path.name for path in SOURCES] == ["cylinder.py", "cylinder_cli.py", "cylinder_lint.py"]


@pytest.mark.parametrize("source", SOURCES, ids=lambda path: path.name)
def test_source_file_stays_within_its_limit_of_executable_lines(source):
    # The limits on each function are checked by ruff and complexipy: see pyproject.toml.
    count = len(executable_lines(source.read_text(encoding="utf-8")))

    assert count <= MAX_EXECUTABLE_LINES

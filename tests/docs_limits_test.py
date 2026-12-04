import ast
import pathlib
import re

REPO = pathlib.Path(__file__).parent.parent
MAX_LINES = 500


def code_line_count(path):
    """Count the lines of a python file that hold code: not blank lines, comments, or docstrings."""
    source = path.read_text(encoding="utf-8")
    docstring_lines = set()
    for node in ast.walk(ast.parse(source)):
        match node:
            # a string that is a statement on its own
            case ast.Expr(value=ast.Constant(value=str())):
                docstring_lines.update(range(node.lineno, node.end_lineno + 1))
    return sum(
        1
        for number, line in enumerate(source.splitlines(), start=1)
        if line.strip() and not line.strip().startswith("#") and number not in docstring_lines
    )


def markdown_files():
    return [REPO / "README.md", *sorted((REPO / "docs-src").rglob("*.md"))]


def test_markdown_files_stay_short_enough_to_load_one_at_a_time():
    lengths = {
        str(path.relative_to(REPO)): len(path.read_text(encoding="utf-8").splitlines()) for path in markdown_files()
    }
    assert {name: length for name, length in lengths.items() if length >= MAX_LINES} == {}


def test_framework_is_as_small_as_the_docs_say():
    code_lines = code_line_count(REPO / "src" / "cylinder.py")
    for path in (REPO / "README.md", REPO / "docs-src" / "index.md"):
        claim = re.search(r"less\s+than\s+(\d+)\s+lines\s+of\s+code", path.read_text(encoding="utf-8"))
        assert claim, f"{path.name} no longer says how many lines of code the framework has"
        assert code_lines < int(claim[1]), f"{path.name} says: {claim[0]}"


def test_ci_tests_the_oldest_versions_that_the_package_and_the_docs_allow():
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    workflow = (REPO / ".github" / "workflows" / "testing.yaml").read_text(encoding="utf-8")
    reference = (REPO / "docs-src" / "reference.md").read_text(encoding="utf-8")
    oldest_python = re.search(r'requires-python = ">=([\d.]+)"', pyproject)[1]
    # The package allows no Werkzeug that the tests have not run on: a release cannot be changed once it
    # is published, and Werkzeug takes away what it has warned about.
    oldest_werkzeug, first_werkzeug_not_allowed = re.search(r'"werkzeug>=([\d.]+),<([\d.]+)"', pyproject).groups()

    # what pyproject.toml says of the oldest Python in three places: the package needs it, the package is
    # listed for it, and the linter reads the code as it
    listed_pythons = re.findall(r'"Programming Language :: Python :: (\d+\.\d+)"', pyproject)
    assert min(listed_pythons, key=lambda version: tuple(map(int, version.split(".")))) == oldest_python
    assert f'target-version = "py{oldest_python.replace(".", "")}"' in pyproject

    # requirements.txt is compiled from requirements.in, and the first CI job tests with what it pins
    requirements = (REPO / "requirements.in").read_text(encoding="utf-8").splitlines()
    assert f"werkzeug>={oldest_werkzeug},<{first_werkzeug_not_allowed}" in requirements

    assert f'python-version: "{oldest_python}"' in workflow
    assert f'"werkzeug=={oldest_werkzeug}"' in workflow
    assert f"Python {oldest_python} or newer" in reference
    assert f"{oldest_werkzeug} or newer, and older than {first_werkzeug_not_allowed}" in reference


def test_ci_tests_every_python_that_the_package_is_listed_for():
    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    workflow = (REPO / ".github" / "workflows" / "testing.yaml").read_text(encoding="utf-8")
    listed_pythons = re.findall(r'"Programming Language :: Python :: (\d+\.\d+)"', pyproject)

    assert listed_pythons
    assert [version for version in listed_pythons if f'"{version}"' not in workflow] == []


def test_every_job_but_the_deploy_holds_up_a_merge():
    # Branch protection asks for "all tests job", and auto-merge waits for no other job of this workflow. The
    # job for the oldest Python once failed after a merge, because no check that was asked for waited for it.
    workflow = (REPO / ".github" / "workflows" / "testing.yaml").read_text(encoding="utf-8")
    jobs = dict(re.findall(r"^  (\w+):\n((?:    .*\n|\n)*)", workflow.split("\njobs:\n", 1)[1], re.MULTILINE))
    gate = jobs.pop("all_tests_job")

    assert "    name: all tests job\n" in gate
    # a required check that is skipped counts as passed, so it has to run when a job that it needs has failed
    assert "    if: always()\n" in gate
    needs = re.search(r"^    needs: \[(.*)\]$", gate, re.MULTILINE)[1].split(", ")
    assert sorted(needs) == sorted(set(jobs) - {"deploy_site_job"})


def test_skill_file_references_every_guide_page():
    skill = (REPO / "docs-src" / "_extra" / "SKILL.md").read_text(encoding="utf-8")
    # The skill file is for building an app. It leaves out the pages that say why to use Cylinder, what
    # the skill file is, how the framework itself is written, and what changed between releases.
    not_for_building_an_app = ("index", "ai-assistants", "design", "changelog", "changelog-older")
    pages = [
        path.stem
        for path in sorted((REPO / "docs-src").glob("*.md"))
        if path.stem not in not_for_building_an_app
    ]
    missing = [page for page in pages if f"_sources/{page}.md.txt" not in skill]
    assert missing == []

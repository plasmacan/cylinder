import pathlib
import re

REPO = pathlib.Path(__file__).parent.parent
MAX_LINES = 500

# Anchors on the docs home page that the README published with v0.2.3 links to. That README is the
# PyPI project description and cannot be edited, so these must keep resolving.
LEGACY_HOME_ANCHORS = [
    "routing-basics",
    "http-method-routing",
    "static-files",
    "dynamic-paths-dynamic-route-handling",
    "hooks",
    "error-handling",
    "abort",
    "redirects",
    "exception-handlers",
    "application-composition",
    "html-templates-and-jinja2",
    "databases-sqlalchemy",
    "sessions",
    "configuration-and-environments",
    "operations-and-development",
    "testing",
    "logging-configuration",
    "streaming",
    "thread-safety",
]


def markdown_files():
    return [REPO / "README.md", *sorted((REPO / "docs-src").rglob("*.md"))]


def test_markdown_files_stay_short_enough_to_load_one_at_a_time():
    too_long = {
        str(path.relative_to(REPO)): len(path.read_text(encoding="utf-8").splitlines())
        for path in markdown_files()
        if len(path.read_text(encoding="utf-8").splitlines()) >= MAX_LINES
    }
    assert too_long == {}


def test_docs_home_keeps_the_anchors_the_published_readme_links_to():
    home = (REPO / "docs-src" / "index.md").read_text(encoding="utf-8")
    explicit_targets = set(re.findall(r"^\(([a-z0-9-]+)\)=$", home, re.M))
    headings = re.findall(r"^#+ (.+)$", home, re.M)
    heading_slugs = {re.sub(r"[^a-z0-9 -]", "", heading.lower()).replace(" ", "-") for heading in headings}
    missing = [anchor for anchor in LEGACY_HOME_ANCHORS if anchor not in explicit_targets | heading_slugs]
    assert missing == []


def test_skill_file_references_every_guide_page():
    skill = (REPO / "docs-src" / "_extra" / "SKILL.md").read_text(encoding="utf-8")
    pages = [
        path.stem
        for path in sorted((REPO / "docs-src").glob("*.md"))
        if path.stem not in ("index", "ai-assistants")
    ]
    missing = [page for page in pages if f"_sources/{page}.md.txt" not in skill]
    assert missing == []

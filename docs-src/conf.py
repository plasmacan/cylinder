# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# http://www.sphinx-doc.org/en/master/config


import pathlib
import re

# -- Project information -----------------------------------------------------

project = "cylinder"
author = "Chris Wheeler"
# The version in the title of every page. It is read from the code, so that a release cannot leave it
# behind.
framework_source = (pathlib.Path(__file__).parent.parent / "src" / "cylinder.py").read_text(
    encoding="utf-8"
)
release = re.search(r'^__version__ = "(.+)"$', framework_source, re.MULTILINE)[1]


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = ["sphinx.ext.autosectionlabel", "myst_parser"]
autosectionlabel_prefix_document = True
html_show_sourcelink = True
myst_heading_anchors = 7

# Add any paths that contain templates here, relative to this directory.
templates_path = ["_templates"]

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store", "_extra"]

# Files in this directory are copied to the root of the site as they are. SKILL.md lives here so that it
# is published as raw Markdown at /SKILL.md and is not built into a page.
html_extra_path = ["_extra"]


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = "sphinx_rtd_theme"
html_logo = "_static/logo.png"

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ["_static"]


master_doc = "contents"
html_sidebars = {
    "**": [
        "globaltoc.html",
        "relations.html",
        "sourcelink.html",
        "searchbox.html",
        "index.html",
        "contents.html",
    ]
}

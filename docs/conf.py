# Configuration file for the Sphinx documentation builder.
#
# For the full list of built-in configuration values, see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

import os
import sys
from importlib import metadata
from pathlib import Path

# Add the project root to the path so we can import oban
sys.path.insert(0, str(Path(__file__).parent.parent))

# -- Project information -----------------------------------------------------

project = "Oban"
author = "Soren LLC"
copyright = f"2025 {author}"

release = metadata.version("oban")
version = release.rsplit(".", 1)[0]

# -- General configuration ---------------------------------------------------

extensions = [
    "sphinx.ext.autodoc",  # Auto-generate docs from docstrings
    "sphinx.ext.napoleon",  # Support for Google-style docstrings
    "sphinx.ext.viewcode",  # Add links to highlighted source code
    "sphinx.ext.intersphinx",  # Link to other project's documentation
    "sphinx_click",  # Auto-generate CLI documentation, must load before typehints
    "sphinx_autodoc_typehints",  # Better type hint rendering
    "sphinx_design",  # Tabs, cards, and other UI components
    "myst_parser",  # Markdown support
    "sphinx_llm.txt",  # Markdown pages and an llms.txt index for agents
]

templates_path = ["_templates"]
exclude_patterns = [".DS_Store", "_build"]

# -- Options for HTML output -------------------------------------------------

html_theme = "sphinx_book_theme"
html_title = "Oban for Python"
html_static_path = ["_static"]
html_css_files = ["custom.css"]
html_logo = "_static/oban-py-logo.svg"

html_sidebars = {
    "**": [
        "navbar-logo.html",
        "version-switcher-sidebar.html",
        "search-button-field.html",
        "sbt-sidebar-nav.html",
    ]
}

html_theme_options = {
    "repository_url": "https://github.com/oban-bg/oban-py",
    "use_repository_button": True,
    "use_edit_page_button": False,
    "use_fullscreen_button": False,
    "show_toc_level": 2,
    "navigation_with_keys": True,
    "navbar_persistent": [],
    "show_navbar_depth": 1,
    "switcher": {
        "json_url": os.environ.get(
            "DOCS_SWITCHER_URL", "https://oban.pro/docs/py/switcher.json"
        ),
        "version_match": release,
    },
}

# -- Extension configuration -------------------------------------------------

# Napoleon settings for Google-style docstrings
napoleon_google_docstring = True
napoleon_numpy_docstring = False
napoleon_include_init_with_doc = True
napoleon_include_private_with_doc = False
napoleon_include_special_with_doc = True
# The Markdown build can't render admonitions, so examples and notes fall back to plain headings.
# Sphinx injects `tags` into this file, which linters and type checkers can't see.
markdown_build = tags.has("sphinx_llm_markdown")  # noqa: F821  # ty: ignore[unresolved-reference]
napoleon_use_admonition_for_examples = not markdown_build
napoleon_use_admonition_for_notes = not markdown_build
napoleon_use_admonition_for_references = False
napoleon_use_ivar = False
napoleon_use_param = True
napoleon_use_rtype = True
napoleon_preprocess_types = False
napoleon_type_aliases = None
napoleon_attr_annotations = True

# Autodoc settings
autodoc_default_options = {
    "members": True,
    "member-order": "bysource",
    "special-members": "__init__",
    "undoc-members": True,
    "exclude-members": "__weakref__",
}
autodoc_typehints = "description"
autodoc_class_signature = "separated"

# Intersphinx mapping to link to other projects
intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "psycopg": ("https://www.psycopg.org/psycopg3/docs/", None),
}

# MyST parser settings
myst_enable_extensions = [
    "colon_fence",  # ::: fences
    "deflist",  # Definition lists
    "fieldlist",  # Field lists
    "substitution",  # Substitutions
]

# Markdown pages and llms.txt, published as `page.md` beside each `page.html`
llms_txt_suffix_mode = "replace"

# Keyword-only markers in signatures are kept as inline code, which is all Markdown needs
llms_txt_suppress_unknown_node_warnings = ["abbreviation"]

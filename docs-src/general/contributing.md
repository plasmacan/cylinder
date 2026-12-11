# Contributing to Plasma Cylinder

Plasma Cylinder uses [pre-commit](https://github.com/pre-commit/pre-commit) to enforce the coding
standards. This is enforced in CI, but should be set up locally as well.

Minimum system requirements are:

-   Ruby 2.7+
-   Python 3.12+

Cylinder itself runs on Python 3.11. The newer Python is for the tools in `requirements.txt`, which no
longer install on anything older.

After installing the prerequisites, enter the repo directory and create a new python virtual environment
using `python -m venv venv`

Enter the virtual environment using `source venv/bin/activate` (or `.\venv\Scripts\activate` on windows)

From within the virtual environment, install the requirements `pip install -r requirements.txt`

Now, set up the pre-commit hook using `pre-commit install`

To confirm all of the hooks work, run `pre-commit run -a`

Before pushing, run `pytest`. Besides the tests, it builds this documentation into `docs-preview` and a
coverage report into `.repo-reports/coverage`, neither of which is committed. Read the preview through a
server, with `python -m http.server -d docs-preview -b 127.0.0.1`, at <http://127.0.0.1:8000>. Opened from
disk, its search lists pages without the passages that match, because a browser lets such a page read no
other file.

Pytest is also run in CI. A failing test will block a merge, so make sure the tests are passing before
making a pull request.

## What CI does

CI checks your branch and never changes your files, but for one merge: `autoupdate.yaml` merges `main` into
an open pull request when `main` moves ahead of it. `.github/workflows/testing.yaml` says what each job
runs, and why, in its comments.

The first job runs every pre-commit hook, `pytest`, and the documentation build. A hook that changes a file
counts as a failure, so run `pre-commit run -a` locally and commit the result. `pytest` requires 100%
coverage, turns every warning into an error, and holds each of the two files in `src` to 1,000 executable
lines. The other jobs run the tests on the oldest Python and Werkzeug that `pyproject.toml` allows, on each
Python that the package is listed for, and on Windows and macOS. The macOS run is on `main` only, after a
merge, because GitHub fails a job that waits too long for a macOS runner.

The Windows and macOS job installs the newest Werkzeug, so it is where a new release is noticed. A call
that it warns about fails there first: replace the call, and do not silence the warning. The
[design notes](../design.md#what-is-not-asked-of-werkzeug) say which calls were replaced. Once the tests
pass on a new minor release, raise the upper bound in `pyproject.toml` and in the
[reference](../reference.md#requirements).

Tests keep the workflow, `pyproject.toml`, and the reference in step. They fail where one is changed
without the others: a new oldest Python or Werkzeug, a newly listed Python, or a job that `all tests job`
does not wait for. Branch protection asks for that one job, so a failure in any of the others holds up a
merge.

On a push to `main`, CI also publishes the documentation to GitHub Pages, with the coverage and code
quality reports. `docs-src` is the only copy of the documentation.

## Changing dependencies

`requirements.txt` is generated from `requirements.in` and is not edited by hand. After changing
`requirements.in`, regenerate it on Linux with the Python version that the first CI job uses, so that it
contains the Linux-only packages:

```bash
pip-compile requirements.in --generate-hashes --strip-extras --allow-unsafe
```

On Windows, run that command inside WSL.

## Actions in the workflows

A workflow names each action that it uses by a commit, with the version in a comment, because a tag can be
moved to other code and a commit cannot. The image that `autoupdate.yaml` runs is named by its digest for
the same reason. To move to a newer release, change the commit and the comment together:

```bash
gh api repos/actions/checkout/commits/v5.1.0 --jq .sha
```

`autoupdate.yaml` and `automerge.yaml` are given a personal access token. `automerge.yaml` gives it to no
action, and turns on auto-merge by calling `gh` itself. It runs on `pull_request_target`, because a pull
request from Dependabot is given no secrets under `pull_request`. On that event a pull request from a fork
starts it with the token, so it never checks out the pull request: the file that runs is the one on `main`.
A public repository starts a workflow on that event only where an Actions policy allows it. The one under
Settings, Actions, Policies allows it for `automerge.yaml` alone, so a run of it that ends in a startup
failure points to the policy first.

## Working on the documentation

The documentation is the Markdown in `docs-src`. CI builds it with Sphinx and publishes it to GitHub Pages.

-   **One topic per page, and every page under 500 lines.** Each page is also published as raw Markdown,
    and the [skill file for AI assistants](../ai-assistants.md) loads pages one at a time. A page that
    grows past the limit should be split. A test enforces this.
-   **The changelog lists what an upgrade asks of an app.** Each entry is a change that an existing app,
    its tests, or its clients could notice, with what to do about it, in a line or two. What a release adds
    or fixes without asking anything of an app gets one line, or none.
-   **`docs-src/_extra/SKILL.md` is published as it is** at the root of the site, and again as `llms.txt`
    without its frontmatter. When you add a page to the guide, add it to the table of references in that
    file. A test checks that none is missing.
-   **Keep the comments short too.** A comment in `src/cylinder.py` says what the code does, and gives a
    reason that fits in a line or two. A longer reason goes into the [design notes](../design.md): what was
    measured, and what was considered and not done. Read that page before you change the file.
-   **Run the examples.** Code in the documentation should be code that was run.

## Releasing

1.  Set `__version__` in `src/cylinder.py` to the new version, such as `0.3.0`, and the `rev` in
    [On every change](../cli.md#on-every-change) to its tag, `v0.3.0`.
2.  In `docs-src/changelog.md`, rename the `Unreleased` section to the version number.
3.  Merge that change to `main`, and wait for the testing workflow to pass there. That run is the only one
    of the merged commit, and the only one on macOS. The release workflow runs no tests.
4.  Publish a GitHub release on `main` with that tag, such as `v0.3.0`. The release workflow checks that
    the tag matches `__version__`, then uploads to Test PyPI and to PyPI. It publishes the commit that the
    tag is on, whatever branch that is: GitHub has no branch filter for a release.

A tag on its own does not publish anything; the workflow runs when a release is published. The README at
that commit becomes the project description on PyPI and cannot be changed afterwards.

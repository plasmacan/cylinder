# Contributing to Plasma Cylinder

Plasma Cylinder uses ([pre-commit](https://github.com/pre-commit/pre-commit) to enforce the the coding
standards. This is enforced in CI, but should be set up locally as well.

Minimum system requirements are:

-   Java 8+
-   Ruby 2.7+
-   Python 3.10+

After installing the prerequisites, enter the repo directory and create a new python virtual environment
using `python -m venv venv`

Enter the virtual environment using `./venv/Scripts/activate` (or `.\venv\Scripts\activate` on windows)

From within the virtual environment, install the requirements `pip install -r requirements.txt`

Now, set up the pre-commit hook using `pre-commit install`

To confirm all of the hooks work, run `pre-commit run -a`

Before pushing, make sure to run `pytest`. Running that command will not only perform all of the functional
tests, but will also build a test copy of the documentation (this documentation: which you are reading now)
and produce a beautiful HTML coverage report. The documentation is written to the `docs-preview` directory
and the coverage report to `.repo-reports/coverage`. Neither is committed.

Pytest is also run in CI. A failing test will block a merge, so make sure the tests are passing before
making a pull request.

## What CI does

CI checks your branch and never changes it. It does not commit or push, so the head of a pull request is
always a commit that you pushed.

On every push and pull request, CI:

-   installs `requirements.txt` exactly as committed
-   runs every pre-commit hook. Several hooks fix files in place, and a hook that changes a file counts as
    a failure, so run `pre-commit run -a` locally and commit the result
-   runs `pytest`, which requires 100% test coverage
-   builds this documentation from `docs-src`, treating warnings as errors

On a push to `main`, CI also publishes the built documentation to GitHub Pages, together with the coverage
and code quality reports and the data behind the badges in the README. None of that generated output is
kept in the repository: `docs-src` is the only copy of the documentation.

## Changing dependencies

`requirements.txt` is generated from `requirements.in` and is not edited by hand. After changing
`requirements.in`, regenerate it on Linux with the Python version that CI uses, so that it contains the
Linux-only packages:

```bash
pip-compile requirements.in --generate-hashes --strip-extras --allow-unsafe
```

On Windows, run that command inside WSL.

import os
import re
import shutil
import subprocess
import sys

sys.path.append(os.getcwd())

import src.cylinder

code_version = src.cylinder.__version__

print(f"code version is {code_version}")

release_tag = sys.argv[1]

print(f"release tag is {release_tag}")

# numbers and dots alone: a version with a suffix, such as 1.0.0rc1 or 1.0.0-dev, is not published
if not re.fullmatch(r"\d+(\.\d+)*", code_version):
    print("code version must be numbers with dots between them, such as 1.0.0, to publish")
    sys.exit(1)

if release_tag != f"v{code_version}":
    print(f'release tag must be the code version with a "v" before it, v{code_version}, to publish')
    sys.exit(2)

shutil.rmtree("dist", ignore_errors=True)
shutil.rmtree("build", ignore_errors=True)

subprocess.run(["python", "-m", "build"], check=True)
subprocess.run(["twine", "check", "dist/*"], check=True)
subprocess.run(
    [
        "twine",
        "upload",
        "--repository-url",
        os.environ["REPO_URL"],
        "dist/*",
        "--non-interactive",
        "--username",
        "__token__",
        "--password",
        os.environ["PYPI_KEY"],
        "--verbose",
    ],
    check=True,
)

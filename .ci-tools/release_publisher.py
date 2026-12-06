import glob
import os
import re
import shutil
import subprocess
import sys
import sysconfig

sys.path.append(os.path.join(os.getcwd(), "src"))

import cylinder

code_version = cylinder.__version__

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
# The wheel is installed and imported where src is not on the path (-I leaves the working directory off it
# too), so that a wheel that was built without a module, or with another version of one, is not published.
subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", *glob.glob("dist/*.whl")], check=True)
check_version = (
    f"import cylinder, cylinder_cli; assert cylinder.__version__ == {code_version!r}, cylinder.__file__"
)
subprocess.run([sys.executable, "-I", "-c", check_version], check=True)
# So does the command that it installs, which a wheel that lost its entry point would not have.
command = shutil.which("cylinder", path=sysconfig.get_path("scripts"))
if command is None:
    print("the wheel installs no cylinder command")
    sys.exit(3)
subprocess.run([command, "--help"], check=True, stdout=subprocess.DEVNULL)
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

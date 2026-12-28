"""The cylinder command: what it says of a request and of a webapp, held against what a server does with them."""

import ast
import builtins
import concurrent.futures
import importlib.util
import io
import json
import os
import pathlib
import pdb
import re
import runpy
import sys
import tomllib
import warnings

import pytest

import cylinder
import cylinder_cli

REPO = pathlib.Path(__file__).parent.parent
CHAT = "examples/chat/webapps/chat"
# a file that does nothing to the response: every line of it runs when it is called
RETURNS = "def main(response):\n    return response\n"
FILE_SERVER = "from cylinder import static_file as main\n"
# a .tree. handler that tells the paths beneath it apart, as one has to
TREE = "def main(response, remainder):\n    return response\n"
# one finding as the command prints it: "path:line: level: message [code]"
FINDING = re.compile(r"^(?P<path>\S+?)(?::(?P<line>\d+))?: (?P<level>error|warning): .* \[(?P<code>[a-z-]+)\]$", re.M)


class Webapp:
    """The webapp named "site" in the working directory: its files, the command run on it, and a server for it."""

    def __init__(self, directory, capsys, caplog):
        self.directory, self.capsys, self.caplog = directory, capsys, caplog

    def write(self, files):
        """Write files, given as {path: source} or as paths alone, each of which then returns its response."""
        for name, source in files.items() if isinstance(files, dict) else dict.fromkeys(files, RETURNS).items():
            path = self.directory / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return self

    def command(self, *args):
        """Return (exit status, what was printed) for the command with these arguments."""
        status = cylinder_cli.main(list(args))
        return status, self.capsys.readouterr().out

    def check(self, *options, app="site"):
        """Return (exit status, findings) for "cylinder check site", each finding as (path, line, level, code).

        app=None leaves the app out, for the command's own default.
        """
        status, printed = self.command("check", *([app] if app else []), *options)
        return status, [(m["path"], int(m["line"] or 0), m["level"], m["code"]) for m in FINDING.finditer(printed)]

    def client(self, extras=None):
        def app_map(request):
            return self.directory, "site", extras

        return cylinder.get_app(app_map, log_handler=self.caplog.handler).test_client()

    def status(self, url, method="GET", extras=None, **kwargs):
        """Return the status that a server answers a request with."""
        return self.client(extras).open(url, method=method, **kwargs).status_code

    def made_by(self, script):
        """Return a client for the app that a script makes. The script is run.

        It is run as a module with a loader, as an imported script is: a traceback through one with none
        warns on python 3.15, and a warning fails a test.
        """
        spec = importlib.util.spec_from_file_location("script", self.directory / script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.app.test_client()

    def served(self, script, url, method="GET", **kwargs):
        """Return the status that the app which a script makes answers a request with."""
        return self.made_by(script).open(url, method=method, **kwargs).status_code


def app_script(define, options=""):
    """Return a script that makes an app with app_map() as define has it, and get_app() given the options."""
    return (
        "import pathlib\n\nimport cylinder\n\nHERE = pathlib.Path(__file__).parent\n\n\n"
        f"{define}\n\n\napp = cylinder.get_app(app_map{options})\n"
    )


# app_map() for the webapp named "site" beside the script, with its return on line 9 of app_script()
SITE_MAP = 'def app_map(request):\n    return HERE, "site"'


@pytest.fixture()
def site(tmp_path, monkeypatch, capsys, caplog):
    monkeypatch.chdir(tmp_path)
    return Webapp(tmp_path, capsys, caplog)


def _symlink_or_skip(link, target):
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        if os.name != "nt":
            raise
        pytest.skip("this account may not make symbolic links")


# What a server does with a request

ROUTED = [
    "site.page.get.py",
    "site.hook.early.py",
    "site.hook.late.py",
    "site.404.py",
    "site.500.py",
    "site/about.page.get.py",
    "site/about.page.post.py",
    "site/form.page.default.py",
    "site/form.page.get.py",
    "site/files.tree.get.py",
    "site/files/deep/x.page.get.py",
    "site/any.tree.default.py",
    "site/admin.hook.early.py",
    "site/admin.hook.late.py",
    "site/admin.405.py",
    "site/admin.page.get.py",
    "site/admin/reports.page.get.py",
    "site/users/{user_id}.page.get.py",
    "site/users/{user_id}.hook.early.py",
    "site/users/{user_id}/posts.page.get.py",
    "site/users/me.page.get.py",
    "site/users/admin.hook.late.py",
    "site/both/{a}.page.get.py",
    "site/both/{b}.page.get.py",
    "site/both.500.py",
    "site/clash/{request}.page.get.py",
    "site/head.page.get.py",
    "site/head.page.head.py",
]
REQUESTS = [
    ("GET", "/"),
    ("GET", ""),
    ("POST", "/"),
    ("GET", "/about"),
    ("POST", "/about"),
    ("PUT", "/about"),
    ("HEAD", "/about"),
    ("GET", "/about/"),
    ("GET", "//about"),
    ("GET", "/about/../about"),
    ("GET", "/./about"),
    ("GET", "\\about"),
    ("GET", "/About"),
    ("GET", "/about/more"),
    ("DELETE", "/form"),
    ("GET", "/form"),
    ("GET", "/files"),
    ("GET", "/files/a/b"),
    ("POST", "/files/a/b"),
    ("GET", "/files/deep"),
    ("GET", "/files/deep/x"),
    ("PATCH", "/any/thing/at/all"),
    ("GET", "/admin"),
    ("POST", "/admin"),
    ("GET", "/admin/reports"),
    ("GET", "/admin/nothing"),
    ("GET", "/users"),
    ("GET", "/users/7"),
    ("POST", "/users/7"),
    ("GET", "/users/7/posts"),
    ("GET", "/users/7/nothing"),
    ("GET", "/users/me"),
    ("GET", "/users/admin"),
    ("GET", "/users/{user_id}"),
    ("GET", "/both/x"),
    ("GET", "/both/x/y"),
    ("GET", "/both"),
    ("GET", "/clash/x"),
    ("GET", "/head"),
    ("HEAD", "/head"),
    ("HEAD", "/form"),
    ("M-SEARCH", "/about"),
    ("DEFAULT", "/form"),
    ("GET", "/nothing/here"),
]


@pytest.mark.parametrize(("method", "path"), REQUESTS)
def test_route_of_a_request_is_the_files_that_a_server_runs_for_it(site, method, path):
    site.write(ROUTED)
    response = site.client().open("/", method=method, environ_overrides={"PATH_INFO": path})
    ran = [record.args[0] for record in site.caplog.records if record.msg == "passing request to %s"]

    route = cylinder_cli.route_of(cylinder_cli.site_of("site"), method, path, ())

    answered_by = [route.handlers[route.status]] if route.status in route.handlers else []
    assert ran == [*route.early, *filter(None, [route.page]), *answered_by, *route.late]
    assert response.status_code == (route.status or 200)
    assert response.headers.get("Allow") == (", ".join(route.allow) if route.allow else None)


def test_parameters_of_cylinder_are_the_ones_that_a_server_says_are_available(site):
    # one line, so that every line of the file has run although its main() is never called
    site.write({"site.page.get.py": 'def main(nothing_has_this_name): return ""\n'})

    assert site.status("/") == 500

    available = re.search(r"Available parameters: (.*)", site.caplog.text)[1]
    assert available.split(", ") == sorted(cylinder_cli.OWN_PARAMETERS)


def test_explain_names_the_files_of_a_request_in_the_order_that_they_run(site):
    site.write({
        "site.hook.early.py": "def main(request, response, abort):\n    return response\n",
        "site.hook.late.py": RETURNS,
        "site.404.py": "def main(response, render):\n    return response\n",
        "site/api.hook.early.py": "def main(response, store, g=None):\n    return response\n",
        "site/api.500.py": RETURNS,
        "site/api/users/{user_id}.page.delete.py": "def main(response, *, user_id, store):\n    return response\n",
        "site/api/users/{user_id}.page.get.py": 'def main(nothing):\n    return ""\n',
    })

    status, printed = site.command("explain", "site", "delete", "http://localhost:8080/api/users/a%20b?x=1#top")

    assert status == 0
    assert printed.splitlines() == [
        "DELETE /api/users/a b",
        "",
        "Runs, in this order:",
        "  early hook  site.hook.early.py                       main(request, response, abort)",
        "  early hook  site/api.hook.early.py                   main(response, store, g=None)",
        "  page        site/api/users/{user_id}.page.delete.py  main(response, *, user_id, store)",
        "  late hook   site.hook.late.py                        main(response)",
        "",
        "Error handlers on its path, each for its status:",
        "  404         site.404.py                              main(response, render)",
        "  500         site/api.500.py                          main(response)",
        "",
        'Placeholder: user_id = "a b"',
        "Asked of app_map(): g, render, store",
        "",
        "Found nothing wrong.",
    ]


def test_explain_says_how_a_request_that_no_page_serves_is_answered(site):
    site.write(["site.hook.early.py", "site/about.page.get.py", "site/about.page.post.py", "site/files.tree.get.py"])

    assert site.command("explain", "site", "PUT", "/about")[1].splitlines()[3:5] == [
        "  early hook  site.hook.early.py  main(response)",
        "  page        none serves it: the request is a 405, with Allow: GET, HEAD, POST",
    ]
    assert "  page        none serves it: the request is a 404" in site.command("explain", "site", "GET", "/no")[1]
    assert (
        "the request is a 404, as a URL is served in one spelling only: /about"
        in site.command("explain", "site", "GET", "//about/")[1]
    )
    assert "the request is a 501" in site.command("explain", "site", "M-SEARCH", "/about")[1]
    # no file can be named for the method, in whatever spelling the URL is
    assert "one spelling" not in site.command("explain", "site", "M-SEARCH", "/about/")[1]
    assert "Remainder: ['a', 'b']" in site.command("explain", "site", "GET", "/files/a/b")[1]
    # with nothing that runs and nothing to say of its parameters, the two lists are empty
    assert site.write(["other.page.get.py"]).command("explain", "other", "POST", "/")[1].splitlines() == [
        "POST /",
        "",
        "Runs, in this order:",
        "  page        none serves it: the request is a 405, with Allow: GET, HEAD",
        "",
        "Found nothing wrong.",
    ]


def test_explain_does_not_take_a_placeholder_that_has_no_value_for_an_extra(site):
    site.write({"site/users.hook.early.py": "def main(response, user_id=None, store=None):\n    return response\n"})
    site.write(["site/users.page.get.py", "site/users/{user_id}.page.get.py"])

    assert "Asked of app_map(): store\n" in site.command("explain", "site", "GET", "/users")[1]
    assert site.status("/users") == 200


def test_name_that_the_terminal_cannot_encode_is_printed_with_escapes(site, monkeypatch):
    site.write(["site/\u00e9t\u00e9.page.get.py"])
    printed = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(printed, encoding="ascii"))

    assert cylinder_cli.main(["explain", "site", "GET", "/%C3%A9t%C3%A9/%FF"]) == 0
    sys.stdout.flush()

    assert printed.getvalue().startswith(b"GET /\\xe9t\\xe9/\\ufffd")


def test_explain_says_that_a_placeholder_which_is_refused_is_a_500_before_any_hook(site):
    site.write(["site.hook.early.py", "site.hook.late.py", "site.500.py", "site/both/{a}.page.get.py"])
    site.write(["site/both/{b}.page.get.py"])

    status, printed = site.command("explain", "site", "GET", "/both/x")

    assert status == 1
    assert printed.splitlines()[2:6] == [
        "Runs, in this order:",
        "  page        none is looked for: the request is a 500, as said below",
        "  late hook   site.hook.late.py  main(response)",
        "",
    ]
    assert re.search(r"^site/both: error: the request is a 500 before any hook runs: .* more than one placeholder", printed, re.M)
    assert site.status("/both/x") == 500


def test_explain_reports_what_is_wrong_in_the_files_of_the_request_and_in_no_other(site):
    site.write({
        "site.hook.early.py": "def main(response:\n",
        "site.404.py": "x = 1\n",
        "site/about.page.get.py": FILE_SERVER,
        "site/about.page.post.py": "def main(response, abort):\n    abort(302)\n",
        "site/wrapped.page.get.py": "import functools\n\n@functools.cache\ndef main():\n    return ''\n",
    })

    status, printed = site.command("explain", "site", "GET", "/about")

    assert status == 1
    assert "  early hook  site.hook.early.py      does not compile" in printed
    assert "  page        site/about.page.get.py  cylinder.static_file(request, response, abort)" in printed
    assert "  404         site.404.py             has no main()" in printed
    assert [(m["path"], m["code"]) for m in FINDING.finditer(printed)] == [
        ("site.404.py", "main"),
        ("site.hook.early.py", "syntax"),
        ("site/about.page.get.py", "static"),
    ]
    assert "main is not a def that can be read here" in site.command("explain", "site", "GET", "/wrapped")[1]


def test_explain_reports_a_hook_on_the_path_that_is_a_link_and_does_not_run(site):
    site.write(["site.page.get.py", "elsewhere/hook.py"])
    _symlink_or_skip(site.directory / "site.hook.early.py", site.directory / "elsewhere" / "hook.py")

    status, printed = site.command("explain", "site", "GET", "/")

    assert status == 1
    assert "site.hook.early.py: error: is a link, and nothing is found through a link: it never runs [link]" in printed
    assert "early hook" not in printed


# What is wrong in a site


def test_app_is_cylinder_main_py_where_none_is_named(site):
    site.write({
        "site.page.get.py": RETURNS,
        "site/about.page.get.py": "def main(response, storage): return response\n",
        "cylinder_main.py": app_script('def app_map(request):\n    return HERE, "site", {"store": None}'),
    })

    assert site.check(app=None) == site.check(app="cylinder_main.py") == (1, [("site/about.page.get.py", 1, "error", "parameter")])
    status, printed = site.command("explain", "GET", "/about")
    assert (status, printed.splitlines()[0]) == (1, "GET /about")

    # with no cylinder_main.py here, the command says what to give it
    (site.directory / "cylinder_main.py").unlink()
    for arguments in (["check"], ["explain", "GET", "/about"]):
        with pytest.raises(SystemExit) as exit_of:
            cylinder_cli.main(arguments)
        assert exit_of.value.code == 2
        assert "no cylinder_main.py here: give the script that makes the app" in site.capsys.readouterr().err


def test_extras_are_names_with_any_spaces_around_them_and_nothing_else(site):
    site.write({"site.page.get.py": "def main(response, store, bell):\n    return response\n"})

    assert site.check("--extras", " store , bell,") == (0, [])
    with pytest.raises(SystemExit) as exit_of:
        cylinder_cli.main(["check", "site", "--extras", "store,the-bell"])
    assert exit_of.value.code == 2
    assert "'the-bell' is not the name of a parameter" in site.capsys.readouterr().err


def test_script_that_is_not_there_is_said_to_be_missing_and_not_taken_for_a_webapp(site):
    site.write(["site.page.get.py"])

    with pytest.raises(SystemExit) as exit_of:
        cylinder_cli.main(["check", "cylindr_main.py"])

    assert exit_of.value.code == 2
    assert "there is no script cylindr_main.py" in site.capsys.readouterr().err


def test_explain_with_a_file_where_the_method_goes_says_that_the_url_is_missing(site):
    site.write({"site.page.get.py": RETURNS, "cylinder_main.py": app_script(SITE_MAP)})

    with pytest.raises(SystemExit) as exit_of:
        cylinder_cli.main(["explain", "cylinder_main.py", "GET"])

    assert exit_of.value.code == 2
    assert "'cylinder_main.py' is a file, and not a method: give the method and then the URL" in site.capsys.readouterr().err


def test_script_that_makes_the_app_says_which_webapp_and_which_extras(site):
    site.write({
        "site.page.get.py": "def main(response, store, bell): return response\n",
        "site/about.page.get.py": "def main(response, storage): return response\n",
        "app.py": app_script('def app_map(request):\n    return HERE, "site", {"store": {}, "bell": None}'),
    })

    assert site.check(app="app.py") == (1, [("site/about.page.get.py", 1, "error", "parameter")])
    assert (site.served("app.py", "/"), site.served("app.py", "/about")) == (200, 500)
    # --extras takes the place of what the script says
    assert site.check("--extras", "store,bell,storage", app="app.py") == (0, [])
    assert "  page        site/about.page.get.py  main(response, storage)" in site.command("explain", "app.py", "GET", "/about")[1]


@pytest.mark.parametrize(
    ("define", "is_read"),
    [
        ('EXTRAS = {"store": {}, "bell": None}\n\n\ndef app_map(request):\n    return HERE, "site", EXTRAS', True),
        ('def app_map(request):\n    return HERE, "site", dict(store={}, bell=None)', True),
        # extras that only running the script would tell, as those spread from another dict
        ('SHARED = {"store": {}}\n\n\ndef app_map(request):\n    return HERE, "site", {**SHARED, "bell": None}', False),
        ('EXTRAS = {}\nEXTRAS["store"] = EXTRAS["bell"] = None\n\n\ndef app_map(request):\n    return HERE, "site", EXTRAS', False),
    ],
)
def test_extras_are_read_where_the_script_writes_them_out(site, define, is_read):
    site.write({"site.page.get.py": "def main(response, store, bell, storage): return response\n", "app.py": app_script(define)})

    status, printed = site.command("check", "app.py")

    assert status == is_read
    assert ("site.page.get.py:1: error: main() asks for 'storage'" in printed) == is_read
    assert ("Taken to be extras from app_map()" in printed) != is_read


def test_script_that_does_not_compile_is_an_error(site):
    site.write({"site.page.get.py": RETURNS, "app.py": "def app_map(request:\n"})

    assert site.check(app="app.py") == (1, [("app.py", 1, "error", "syntax")])


@pytest.mark.parametrize(
    "written",
    [
        'HERE / "webapps", "shop"',
        '"webapps", "shop"',
        'os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapps"), SHOP',
        'pathlib.Path(__file__).resolve().parent / "webapps", "shop", None',
    ],
)
def test_directory_of_the_webapp_is_one_from_the_directory_of_the_script(site, monkeypatch, written):
    imports = "import os\n" if "os." in written else ""
    define = f'{imports}\nSHOP = "shop"\n\n\ndef app_map(request):\n    return {written}'
    site.write({"project/webapps/shop.page.get.py": RETURNS, "project/main.py": app_script(define)})

    assert site.command("check", "project/main.py") == (0, "Read 1 handler file of project/webapps/shop.\nFound nothing wrong.\n")
    # served from the directory of the script, as a relative path is meant to be
    monkeypatch.chdir(site.directory / "project")
    assert site.served("project/main.py", "/") == 200


@pytest.mark.parametrize(
    "written",
    [
        'pathlib.Path(__file__).parent.parent / "webapps", "shop"',
        'os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "webapps"), "shop"',
        'pathlib.Path(__file__).parents[1].joinpath("webapps"), "shop"',
    ],
)
def test_directory_of_the_webapp_can_be_above_the_directory_of_the_script(site, written):
    imports = "import os\n" if "os." in written else ""
    define = f"{imports}\n\ndef app_map(request):\n    return {written}"
    site.write({"project/webapps/shop.page.get.py": RETURNS, "project/src/main.py": app_script(define)})

    assert site.command("check", "project/src/main.py") == (0, "Read 1 handler file of project/webapps/shop.\nFound nothing wrong.\n")
    assert site.served("project/src/main.py", "/") == 200


def test_constants_with_a_type_are_read_as_those_without_one(site):
    define = (
        'WEBAPPS: pathlib.Path = HERE / "webapps"\nEXTRAS: dict = {"store": None}\n\n\n'
        'def app_map(request):\n    return WEBAPPS, "shop", EXTRAS'
    )
    site.write({"webapps/shop.page.get.py": "def main(response, store):\n    return response\n", "main.py": app_script(define)})

    # the extras are read too, or the command would say that it took store to be one
    assert site.command("check", "main.py") == (0, "Read 1 handler file of webapps/shop.\nFound nothing wrong.\n")


def test_parent_of_a_relative_path_is_as_python_has_it(site):
    # Path("webapps").parent is ".", and so is the parent of "."
    define = 'def app_map(request):\n    return pathlib.Path("webapps").parent.parent / "webapps", "shop"'
    site.write({"webapps/shop.page.get.py": RETURNS, "main.py": app_script(define)})

    assert site.command("check", "main.py") == (0, "Read 1 handler file of webapps/shop.\nFound nothing wrong.\n")
    assert site.served("main.py", "/") == 200


def test_app_map_that_get_app_is_given_by_name_is_the_one_read(site):
    script = app_script('def route(request):\n    return HERE, "site"').replace("get_app(app_map", "get_app(app_map=route")
    site.write({"site.page.get.py": RETURNS, "main.py": script})

    assert site.check(app="main.py") == (0, [])
    assert site.served("main.py", "/") == 200


@pytest.mark.parametrize(("closed", "status"), [("abort(503)", 503), ("raise RuntimeError('closed')", 500)])
def test_app_that_is_closed_at_the_top_of_app_map_is_still_read(site, closed, status):
    app_map = f'def app_map(request, abort):\n    {closed}\n    return HERE, "site"  # pragma: no cover'
    site.write({"cylinder_main.py": app_script(app_map)})
    site.write({"site.page.get.py": "def main(response):  # pragma: no cover\n    return 5\n"})

    assert site.check(app=None) == (
        1,
        [("cylinder_main.py", 10, "warning", "unreachable"), ("site.page.get.py", 2, "error", "return")],
    )
    assert site.served("cylinder_main.py", "/") == status


def test_return_of_app_map_that_is_never_reached_names_no_webapp(site):
    app_map = 'def app_map(request):\n    return HERE, "site"\n    return HERE, "other"  # pragma: no cover'
    site.write({"cylinder_main.py": app_script(app_map)})
    site.write(["site.page.get.py"])

    assert site.check(app=None) == (0, [("cylinder_main.py", 10, "warning", "unreachable")])
    assert site.served("cylinder_main.py", "/") == 200


def test_app_map_that_can_end_once_its_loop_runs_out_is_a_warning(site):
    define = 'def app_map(request):\n    for host in ("localhost",):\n        if request.host == host:\n            return HERE, "site"'
    site.write({"site.page.get.py": RETURNS, "app.py": app_script(define)})

    assert site.check(app="app.py") == (0, [("app.py", 9, "warning", "app-map")])
    # a host that the loop does not find runs it out, and app_map() returns None: a 500
    assert (site.served("app.py", "/"), site.served("app.py", "/", base_url="http://example.com")) == (200, 500)


APP_MAP_MISTAKES = {
    # each is a 500 for every request, or for the requests that the second value of each sends
    'def app_map(request):\n    return "webapps/site"': (9, "returns 'webapps/site', and not (site_dir"),
    'def app_map(request):\n    return f"{HERE}/site"': (9, "returns a str, and not"),
    'def app_map(request):\n    return HERE, "site", None, {}': (9, "returns 4 values, and not"),
    'def app_map(request):\n    return HERE, "nothing"': (9, "returns a site_name that names nothing in"),
    'def app_map(request):\n    return HERE / "gone", "site"': (9, "returns a site_dir that is not a directory"),
    'def app_map(request):\n    return HERE, "site", {"logger": None}': (9, "gives the extra 'logger', which has the name"),
    "def app_map(request):\n    return HERE, request.host": (9, "takes the webapp from the request, so a client"),
    "def app_map(request):\n    pass": (9, "can end here without returning the webapp"),
}


@pytest.mark.parametrize("define", APP_MAP_MISTAKES)
def test_what_app_map_returns_that_a_server_cannot_use_is_an_error(site, define):
    site.write({"site.page.get.py": RETURNS, "app.py": app_script(define)})
    line, words = APP_MAP_MISTAKES[define]

    status, printed = site.command("check", "app.py")

    assert status == 1
    # the webapp is checked where app_map() names one that a server can use
    finding = rf"app\.py:{line}: error: app_map\(\) .*{re.escape(words)}.* \[app-map\]"
    assert re.fullmatch(rf"(Read 1 handler file of site\.\n)?{finding}\nFound 1 error\.\n", printed)
    assert site.served("app.py", "/", headers={"Host": "nothing"}) == 500


def test_app_map_that_asks_for_what_it_is_not_passed_or_reads_the_body_is_an_error(site):
    site.write({"site.page.post.py": RETURNS})
    site.write({"app.py": app_script('def app_map(request, e):\n    return HERE, "site"')})

    assert site.check(app="app.py") == (1, [("app.py", 8, "error", "parameter")])
    assert site.served("app.py", "/", method="POST") == 500

    site.write({"app.py": app_script('def app_map(request):\n    return HERE, "site", {"form": request.form}')})

    assert site.check(app="app.py") == (1, [("app.py", 9, "error", "body")])
    assert site.served("app.py", "/", method="POST", data={"a": "b"}) == 500

    # everything that Cylinder passes it
    define = 'def app_map(request, response, abort, logger, request_id):\n    return HERE, "site"'
    site.write({"app.py": app_script(define)})

    assert site.check(app="app.py") == (0, [])
    assert site.served("app.py", "/", method="POST") == 200

    # and nothing
    site.write({"app.py": app_script('def app_map():\n    return HERE, "site"')})

    assert site.check(app="app.py") == (0, [])
    assert site.served("app.py", "/", method="POST") == 200


def test_abort_extra_of_the_script_says_for_certain_which_statuses_have_a_class(site):
    payment = "import werkzeug.exceptions\n\n\nclass Payment(werkzeug.exceptions.HTTPException):\n    code = 402\n\n\n"
    site.write({
        "site/pay.page.get.py": "def main(abort): abort(402)\n",
        "site/full.page.get.py": "def main(abort): abort(507)\n",
        "site.402.py": RETURNS,
        "site.507.py": RETURNS,
        "app.py": app_script(payment + 'EXTRA = {402: Payment}\n\n\n' + SITE_MAP, ", abort_extra=EXTRA"),
        "plain.py": app_script(SITE_MAP),
        "options.py": app_script(f"OPTIONS = {{}}\n\n\n{SITE_MAP}", ", **OPTIONS"),
        "made.py": app_script(SITE_MAP, ", abort_extra=dict()"),
    })
    unknown = [
        ("site.402.py", 0, "warning", "error-status"),
        ("site.507.py", 0, "warning", "error-status"),
        ("site/full.page.get.py", 1, "warning", "abort-status"),
        ("site/pay.page.get.py", 1, "warning", "abort-status"),
    ]

    assert site.check(app="app.py") == (
        1,
        [("site.507.py", 0, "error", "error-status"), ("site/full.page.get.py", 1, "error", "abort-status")],
    )
    assert (site.served("app.py", "/pay"), site.served("app.py", "/full")) == (402, 500)
    # with no abort_extra, no status has a class of its own
    assert site.check(app="plain.py") == (1, [(path, line, "error", code) for path, line, _, code in unknown])
    # where the script does not say, or the path of the webapp is given, it may have one
    assert site.check(app="options.py") == site.check(app="made.py") == site.check() == (0, unknown)


def test_check_of_a_site_with_nothing_wrong_exits_with_0(site):
    site.write(["site.page.get.py", "site.hook.late.py", "site.404.py", "site/users/{user_id}.page.get.py"])

    assert site.command("check", "site") == (0, "Read 4 handler files of site.\nFound nothing wrong.\n")
    assert site.write(["one.page.get.py"]).command("check", "one")[1].startswith("Read 1 handler file of one.")


def test_directory_with_nothing_in_it_is_read_like_any_other(site):
    site.write(["site.page.get.py"])
    (site.directory / "site" / "uploads").mkdir(parents=True)

    assert site.command("check", "site") == (0, "Read 1 handler file of site.\nFound nothing wrong.\n")


def test_directory_that_is_named_as_a_handler_file_is_read_where_a_url_leads_into_it(site):
    site.write({"site/v1.2.py/a.page.get.py": "def main(response, nothing): return response\n"})
    site.write(["site.page.get.py"])

    assert site.check("--extras", "") == (1, [("site/v1.2.py/a.page.get.py", 1, "error", "parameter")])
    assert site.status("/v1.2.py/a") == 500

    # With a placeholder beside it, its name is one more value of the placeholder, and nothing leads into
    # it. It is named for "v1", as a handler file of that name is, which takes that one value away.
    site.write(["site/{version}.page.get.py"])

    status, printed = site.command("check", "site", "--extras", "")

    assert (status, printed.splitlines()[0]) == (0, "Read 2 handler files of site.")
    assert [(m["path"], m["code"]) for m in FINDING.finditer(printed)] == [("site/v1", "shadowed")]
    assert [site.status(url) for url in ("/v1.2.py", "/v1.2.py/a", "/v1", "/v2")] == [200, 404, 404, 200]


def test_file_nested_too_deep_for_python_to_compile_is_an_error(site, monkeypatch):
    site.write(["site.page.get.py"])

    def refuse(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded during compilation")

    # What python raises for an expression of some tens of thousands of terms, which a server answers with
    # a 500. How many terms are too many differs from one python to the next, so none is counted on here.
    monkeypatch.setattr(cylinder_cli, "compile", refuse, raising=False)

    status, printed = site.command("check", "site")

    assert status == 1
    assert "\nsite.page.get.py: error: does not compile: maximum recursion depth exceeded during compilation [" in printed


def test_file_that_does_not_compile_is_an_error(site):
    site.write({"site.page.get.py": "def main(response):\n    return response +\n"})

    assert site.check() == (1, [("site.page.get.py", 2, "error", "syntax")])
    assert site.status("/") == 500


def test_file_that_names_nothing_main_is_an_error(site):
    site.write({"site.page.get.py": "def handle(response): return response\n"})

    assert site.check() == (1, [("site.page.get.py", 0, "error", "main")])
    assert site.status("/") == 500


@pytest.mark.parametrize(
    "source",
    [
        "import functools\n\n@functools.wraps(print)\ndef main(response, missing):\n    return response\n",
        "handler = lambda response: response\nmain = handler\n",
        "from helpers import main\n",
        "from helpers import *\n",
        "import main\n",
        "class main:\n    pass\n",
        "if True:\n    def main(response, missing):\n        return response\n",
        "globals()['main'] = print\n",
        "globals().update(main=print)\n",
        "match print:\n    case main:\n        pass\n",
        "async def main(response):\n    return response\n",
    ],
)
def test_main_that_is_not_a_plain_def_at_the_top_of_its_file_is_not_judged(site, source):
    site.write({"site.page.get.py": source})

    assert site.check("--extras", "") == (0, [])


def test_parameter_that_only_an_extra_can_be_is_counted_until_the_extras_are_named(site):
    site.write({
        "site.page.get.py": "def main(response, store, bell):\n    return response\n",
        "site/about.page.get.py": "def main(response, storage, *args, limit=3, **kwargs): return response\n",
        "site/users/{user_id}.page.get.py": "def main(response, user_id, request_id, logger):\n    return response\n",
        "site.hook.late.py": "def main(response, e):\n    return response\n",
    })

    status, printed = site.command("check", "site")
    assert status == 0
    assert printed.splitlines()[1:] == [
        "Found nothing wrong.",
        "Taken to be extras from app_map(), with the files that ask for each: bell (1), storage (1), store (1).",
        "Give the script that makes the app, or name them with --extras: then any other is an error.",
    ]

    assert site.check("--extras", "store,bell") == (1, [("site/about.page.get.py", 1, "error", "parameter")])
    assert site.status("/about", extras={"store": 1, "bell": 2}) == 500
    assert site.status("/", extras={"store": 1, "bell": 2}) == 200
    assert site.status("/users/7") == 200


def test_parameter_after_a_star_is_asked_for_like_any_other(site):
    site.write({"site.page.get.py": 'def main(response, /, *, missing): return ""\n'})

    assert site.check("--extras", "") == (1, [("site.page.get.py", 1, "error", "parameter")])
    assert site.status("/") == 500


def test_placeholder_that_a_file_above_it_asks_for_is_an_error_unless_it_has_a_default(site):
    site.write({
        "site/users.hook.early.py": "def main(response, user_id): return response\n",
        "site/users.hook.late.py": "def main(response, user_id=None):\n    return response\n",
        "site/users.page.get.py": RETURNS,
        "site/users/{user_id}.page.get.py": RETURNS,
    })

    status, printed = site.command("check", "site")

    assert status == 1
    assert "site/users.hook.early.py:1: error: main() asks for 'user_id', which only a URL through {user_id} has [" in printed
    assert len(FINDING.findall(printed)) == 1
    assert (site.status("/users"), site.status("/users/7")) == (500, 200)


def test_placeholder_is_a_warning_where_the_file_that_asks_for_it_may_run_only_beneath_it(site):
    asks = "def main(response, user_id, remainder):\n    return response\n"
    site.write({"site/users.tree.get.py": asks, "site/gone.410.py": asks.replace("user_id", "item")})
    site.write({"site/gone/{item}.page.get.py": "def main(response, abort, item): abort(410)\n"})
    site.write(["site/users.page.get.py", "site/users/{user_id}/posts.page.get.py"])

    # the .page. file serves /users, so the .tree. file beside it serves only what is beneath
    assert site.check() == (
        0,
        [("site/gone.410.py", 1, "warning", "parameter"), ("site/users.tree.get.py", 1, "warning", "parameter")],
    )
    assert [site.status(url) for url in ("/users", "/users/7", "/users/7/a/b", "/gone/3")] == [200, 200, 200, 410]

    # with no .page. file beside it a .tree. file serves its own URL too, and a 404 is the answer to a URL
    # above any placeholder
    site.write({"site/teams.tree.get.py": "def main(response, team, remainder): return response\n"})
    site.write({"site/gone.404.py": "def main(response, item): return response\n"})
    site.write(["site/teams/{team}/posts.page.get.py"])

    assert site.check() == (
        1,
        [
            ("site/gone.404.py", 1, "error", "parameter"),
            ("site/gone.410.py", 1, "warning", "parameter"),
            ("site/teams.tree.get.py", 1, "error", "parameter"),
            ("site/users.tree.get.py", 1, "warning", "parameter"),
        ],
    )
    assert (site.status("/teams"), site.status("/gone/")) == (500, 500)


RETURN_MISTAKES = {
    "def main(response):\n    return {'a': 1}\n": 2,
    "def main(response):\n    return 'gone', 404\n": 2,
    "def main(response):\n    return 404\n": 2,
    "from werkzeug.wrappers import Response\n\n\ndef main(response):\n    return Response('x')\n": 5,
    "def main(response):\n    response.data = 'x'\n": 2,
    "def main(response):\n    return\n": 2,
    "def main(response):\n    return None\n": 2,
    "def main(request, response):\n    if request.args:\n        return response\n": 2,
    "def main(request, response):\n    if request.args:\n        return response\n    else:\n        response.data = 'x'\n": 5,
    "def main(response):\n    with open(__file__):\n        response.data = 'x'\n": 3,
    "async def main(response, lock):\n    async with lock:\n        pass\n": 3,
    'def main(response):\n    """Says what it does, and does nothing."""\n': 2,
    "def main(response): yield response\n": 1,
    "def main(response): yield from ()\n": 1,
    # a try whose handler finishes, with a finally that does too, a match that nothing matches, a call of the logger
    "async def main(response, ready):\n    await ready\n": 2,
    "def main(request, response, logger):\n    try:\n        return response if request.args else int('x')\n"
    "    except ValueError:\n        logger.warning('no')\n": 5,
    "def main(request, response, logger):\n    try:\n        return response if request.args else int('x')\n"
    "    except ValueError:\n        logger.warning('no')\n    finally:\n        dict.clear({})\n": 5,
    "def main(response, logger):\n    response.data = 'x'\n    logger.info('done')\n": 3,
}

# Each ends where its loop ends or where no case of its match is taken, which the source does not tell will
# happen: a loop that returns or raises on its last turn never ends, and the cases of a match can be all there is.
UNSURE_ENDS = {
    "def main(request):\n    match request.args.get('x'):\n        case '1':\n            return 'one'\n": 2,
    "def main(request):\n    for each in ('a',):\n        if request.args:\n            return each\n": 2,
    "def main(request, response):\n    while request.args:\n        return response\n": 2,
    "def main(response):\n    while True:\n        break\n": 2,
    "def main(request, response):\n    for each in (1,):\n        if not request.args:\n            break\n    else:\n"
    "        return response\n": 2,
    "def main(response):\n    for each in (1,):\n        pass\n": 2,
}


@pytest.mark.parametrize("source", RETURN_MISTAKES)
def test_main_that_can_return_none_is_an_error(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (1, [("site.page.get.py", RETURN_MISTAKES[source], "error", "return")])
    if "async" not in source:
        assert site.status("/") == 500
        # the other branch of an if runs too, so that every line of the file has run
        assert site.status("/?x=1") in (200, 500)


@pytest.mark.parametrize("source", UNSURE_ENDS)
def test_main_that_can_return_none_where_the_source_cannot_tell_is_a_warning(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [("site.page.get.py", UNSURE_ENDS[source], "warning", "return")])
    assert site.status("/") == 500
    assert site.status("/?x=1") in (200, 500)


def test_match_whose_cases_cover_every_value_is_no_error(site):
    # no value gets past the last case, which is the point, so coverage is told not to wait for one to
    sizes = (
        "import enum\n\n\nclass Size(enum.Enum):\n    SMALL = 's'\n"
        "    LARGE = 'l'\n\n\ndef main(request):\n    size = Size.LARGE if request.args else Size.SMALL\n"
        "    match size:\n        case Size.SMALL:\n            return 'small'\n"
        "        case Size.LARGE:  # pragma: no branch\n            return 'large'\n"
    )
    site.write({"site.page.get.py": sizes})

    assert site.check("--ignore", "state") == (0, [("site.page.get.py", 11, "warning", "return")])
    assert (site.status("/"), site.status("/?x=1")) == (200, 200)


def test_sure_end_in_one_branch_is_an_error_whatever_another_branch_ends_in(site):
    branches = (
        "def main(request, response):\n    if request.args:\n        for each in request.args.getlist('y'):\n"
        "            return response\n    else:\n        response.data = 'x'\n"
    )
    site.write({"site.page.get.py": branches})

    assert site.check() == (1, [("site.page.get.py", 6, "error", "return")])
    assert (site.status("/"), site.status("/?x=1"), site.status("/?y=1")) == (500, 500, 200)


def test_loop_that_raises_on_its_last_turn_is_no_error(site):
    # the loop never runs out, which is the point, so coverage is told not to wait for it to
    retries = (
        "def main(request, logger):\n    for attempt in range(2):  # pragma: no branch\n        try:\n"
        "            return str(int(request.args['n']))\n        except (KeyError, ValueError):\n"
        "            logger.warning('attempt %d failed', attempt)\n            if attempt == 1:\n                raise\n"
    )
    site.write({"site.page.get.py": retries})

    assert site.check() == (0, [("site.page.get.py", 2, "warning", "return")])
    assert (site.status("/?n=1"), site.status("/")) == (200, 400)


@pytest.mark.parametrize(
    "source",
    [
        "def main(response, abort):\n    abort(404)\n",
        "def main(response):\n    raise LookupError('nothing')\n",
        "def main(response):\n    try:\n        return response\n    finally:\n        pass\n",
        "def main(response):\n    for each in (1,):\n        pass\n    else:\n        return response\n",
        "def main(response):\n    while True:\n        return response\n",
        "def main(response):\n    match response.status_code:\n        case status:\n            return response\n",
        "def main(response):\n    try:\n        return response\n    except ValueError:\n        raise\n",
        "def main(response):\n    for each in (1,):\n        for other in (2,):\n            break\n    else:\n"
        "        return response\n",
        "def main(response, abort, logger):\n    try:\n        logger.info('x')\n    finally:\n        abort(500)\n",
        "def main(response, handlers):\n    handlers['done'](response)\n",
        "def main(response):\n    try:\n        _number = int('1')\n    except ValueError:\n        return 'no'\n"
        "    else:\n        return response\n",
        "def main(response):\n    def helper():\n        return None\n    helper()\n    return response\n",
        "def main(response):\n    helper = lambda: None\n    return helper() or response\n",
        "async def main(response, pool):\n    await pool.close()\n",
    ],
)
def test_main_that_may_always_leave_some_other_way_is_not_said_to_return_none(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [])


@pytest.mark.parametrize(
    ("source", "status"),
    [
        (
            "def main(request, response, abort):\n    if not request.args:\n        abort(400)\n"
            "        return  # pragma: no cover\n    return response\n",
            200,
        ),
        (
            "def main(response, abort):\n    try:\n        abort(400)\n        return None  # pragma: no cover\n"
            "    finally:\n        print('done')\n",
            400,
        ),
    ],
)
def test_return_that_an_abort_comes_before_is_never_reached_and_not_said_to_return_none(site, source, status):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [("site.page.get.py", 4, "warning", "unreachable")])
    assert (site.status("/"), site.status("/?x=1")) == (400, status)


# Each has code that no request can reach, from these lines on, which would be an error if one could.
NEVER_REACHED = {
    "def main(response):\n    return response\n    response.data = 'x'\n": [3],
    "def main(response):\n    return response\n    return 5\n": [3],
    "def main(response, abort):\n    return response\n    abort(302)\n": [3],
    "def main(request, response):\n    if request.args:\n        return response\n    else:\n        return 'x'\n"
    "    print('done')\n": [6],
    "def main(response):\n    while True:\n        return response\n        break\n    print('done')\n": [4, 5],
    "def main(request, response):\n    try:\n        return str(int(request.args['x']))\n"
    "    except (KeyError, ValueError):\n        return response\n    print('done')\n": [6],
    "def main(request, response):\n    try:\n        request.args['x']\n    except KeyError:\n        return 'x'\n"
    "    else:\n        return response\n    print('done')\n": [8],
    "def main(response):\n    try:\n        print('x')\n    finally:\n        return response\n    print('done')\n": [6],
    "def main(request, response):\n    match request.args.get('x'):\n        case '1':\n            return 'one'\n"
    "        case _:\n            return response\n    print('done')\n": [7],
    "def main(response):\n    for each in (1, 2):\n        continue\n        return 5\n    return response\n": [4],
}


@pytest.mark.parametrize("source", NEVER_REACHED)
def test_code_that_is_never_reached_is_a_warning_and_is_not_judged(site, source):
    # with no request to run it, coverage is told not to wait for it, and python warns of a return in a finally
    site.write({"site.page.get.py": "# pragma: no cover\n" + source.replace(":\n", ":  # pragma: no cover\n")})

    # a return in a finally has a warning of its own
    assert site.check("--ignore", "abort-caught") == (
        0,
        [("site.page.get.py", line + 1, "warning", "unreachable") for line in NEVER_REACHED[source]],
    )
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        assert (site.status("/"), site.status("/?x=1")) == (200, 200)


def test_code_after_a_with_or_a_loop_that_can_end_is_judged(site):
    # the with takes the error that its body raises, and goes on
    goes_on = (
        "import contextlib\n\n\ndef main(request, response):\n    with contextlib.suppress(KeyError):\n"
        "        return request.args['x']\n    while True:\n        break\n    response.data = 'x'\n"
    )
    site.write({"site.page.get.py": goes_on})

    assert site.check() == (1, [("site.page.get.py", 9, "error", "return")])
    assert (site.status("/"), site.status("/?x=1")) == (500, 200)


# a break in the else of the inner loop ends the outer one
BREAKS_OUT = "while True:\n    for each in ():  # pragma: no cover\n        pass\n    else:\n        break\n"


def test_code_after_a_loop_that_ends_in_the_else_of_an_inner_one_is_judged(site):
    inside = "".join(f"    {line}\n" for line in BREAKS_OUT.splitlines())
    site.write({"site.page.get.py": f"def main(response):\n{inside}    response.data = 'x'\n"})
    site.write({"site/top.page.get.py": f"{BREAKS_OUT}\n\n{RETURNS}"})
    site.write({"site/read.page.get.py": f"def main():\n    total = 'x'\n{inside}    return total\n"})

    assert site.check() == (1, [("site.page.get.py", 7, "error", "return")])
    assert [site.status(url) for url in ("/", "/top", "/read")] == [500, 200, 200]


def test_code_after_an_abort_that_the_file_defines_itself_is_judged(site):
    own = "def abort(response, text):\n    response.data = text\n\n\ndef main(response):\n    total = 3\n"
    site.write({"site.page.get.py": f"{own}    abort(response, 'stop')\n    response.status_code = 200 + total\n"})
    site.write({"site/read.page.get.py": f"{own}    abort(response, 'stop')\n    return str(total)\n"})
    caught = "    try:\n        abort(response, 'stop')\n    except Exception:  # pragma: no cover\n        pass\n"
    site.write({"site/caught.page.get.py": f"{own}{caught}    return str(total)\n"})

    assert site.check() == (1, [("site.page.get.py", 8, "error", "return")])
    assert [site.status(url) for url in ("/", "/read", "/caught")] == [500, 200, 200]


def test_long_chain_of_elif_is_read_to_its_end(site):
    # a def for each branch would be as long, and one that calls itself for each elif runs out of stack
    branches = "".join(f"    elif name == '{n}':  # pragma: no cover\n        return '{n}'\n" for n in range(600))
    chain = f"def main(request, response):\n    name = request.args.get('x')\n    if name:\n        return name\n{branches}"
    site.write({"site.page.get.py": f"{chain}    else:\n        return response\n"})

    assert site.check("--ignore", "complexity") == (0, [])
    assert (site.status("/"), site.status("/?x=1")) == (200, 200)


@pytest.mark.parametrize("value", ["a" + " + a" * 600, "a" + ".strip()" * 600, "'x'" + " + 'x'" * 600])
def test_long_expression_is_read_to_its_end(site, value):
    # each + and each call is one step deeper in the tree
    source = f"def main(request):\n    a = request.args.get('x', 'y')\n    if {value}:  # pragma: no branch\n        return a\n"
    site.write({"site.page.get.py": f"{source}    return {value}  # pragma: no cover\n"})

    assert site.check() == (0, [])
    assert site.status("/") == 200


def test_yield_that_is_never_reached_still_makes_a_generator_of_main(site):
    site.write({"site.page.get.py": "def main(response):  # pragma: no cover\n    return response\n    yield\n"})

    assert site.check() == (1, [("site.page.get.py", 1, "error", "return")])
    assert site.status("/") == 500


BODY_READS = {
    "str(request.form)": {"data": {"a": "b"}},
    "str(request.files)": {"data": {"a": "b"}},
    "str(request.values)": {"data": {"a": "b"}},
    "str(request.data)": {"data": b"abc"},
    "str(request.stream.read())": {"data": b"abc"},
    "str(request.get_data())": {"data": b"abc"},
    "str(request.json)": {"json": {"a": "b"}},
    "str(request.get_json())": {"json": {"a": "b"}},
}


@pytest.mark.parametrize("read", BODY_READS)
def test_early_hook_that_reads_the_body_is_an_error_unless_it_says_that_it_does(site, read):
    site.write({"site.page.post.py": RETURNS, "site.hook.early.py": f"def main(request): return {read}\n"})

    assert site.check() == (1, [("site.hook.early.py", 1, "error", "body")])
    assert site.status("/", method="POST", **BODY_READS[read]) == 500

    site.write({"site.hook.early.py": f"def main(request):\n    request.shallow = False\n    return {read}\n"})

    assert site.check() == (0, [])
    assert site.status("/", method="POST", **BODY_READS[read]) == 200


def test_late_hook_or_error_handler_that_reads_the_body_is_a_warning(site):
    reads = "def main(request, response):\n    response.data = str(request.form)\n    return response\n"
    site.write({"site.page.post.py": "def main(request):\n    return str(request.form)\n"})
    site.write({"site/gone.page.post.py": "def main(request, abort):\n    request.form\n    abort(404)\n"})
    site.write({"site.hook.late.py": reads, "site.404.py": reads, "site.page.get.py": reads})

    assert site.check() == (0, [("site.404.py", 2, "warning", "body"), ("site.hook.late.py", 2, "warning", "body")])
    # fine after a page that read the body, and a 500 where none did
    assert site.status("/", method="POST", data={"a": "b"}) == 200
    assert site.status("/gone", method="POST", data={"a": "b"}) == 404
    assert site.status("/nothing", method="POST", data={"a": "b"}) == 500


def test_body_is_read_only_of_the_request_that_a_plain_main_asks_for(site):
    own = "import types\n\nrequest = types.SimpleNamespace(data='its own')\n\n\n"
    site.write({
        "site/a.page.get.py": RETURNS,
        # no main() here is passed the request of Cylinder, so what it reads is not the body of one
        "site.hook.early.py": f"{own}def main(response):\n    return request.data\n",
        # and a main() that is not a plain def is not judged
        "site/a.hook.early.py": f"{own}main = lambda response: request.data\n",
    })

    assert site.check() == (0, [])
    assert site.status("/a") == 200


def test_body_is_not_reported_where_the_file_sets_shallow_under_any_name(site):
    opens = "def open_body(asked):\n    asked.shallow = False\n\n\n"
    site.write({"site.hook.early.py": f"{opens}def main(request):\n    open_body(request)\n    return str(request.form)\n"})
    site.write(["site.page.post.py"])

    assert site.check() == (0, [])
    assert site.status("/", method="POST", data={"a": "b"}) == 200


def test_redirect_without_a_url_is_an_error_and_a_status_without_a_class_a_warning(site):
    site.write({
        "site.page.get.py": "def main(abort): abort(302)\n",
        "site/paid.page.get.py": "def main(abort): abort(402)\n",
        "site/fine.page.get.py": 'def main(request, abort):\n    if request.args:\n        abort(302, "/")\n'
        '    if request.cookies:\n        abort(307, location="/")\n    abort(404, "nothing")\n',
    })

    assert site.check("--ignore", "return") == (
        1,
        [("site.page.get.py", 1, "error", "redirect"), ("site/paid.page.get.py", 1, "warning", "abort-status")],
    )
    assert (site.status("/"), site.status("/paid")) == (500, 500)


PLACEHOLDER_MISTAKES = {
    "site/both/{a}.page.get.py site/both/{b}.page.get.py site/both/{b}/deeper.page.get.py": ("site/both", "/both/x"),
    "site/clash/{logger}.page.get.py site/clash/{logger}/deeper.page.get.py": ("site/clash", "/clash/x/deeper"),
    "site/n/{id}/m/{id}.page.get.py": ("site/n/{id}/m", "/n/1/m/2"),
    "site/shop/{store}.page.get.py": ("site/shop", "/shop/x"),
}


@pytest.mark.parametrize("files", PLACEHOLDER_MISTAKES)
def test_placeholder_that_a_server_refuses_is_one_error_for_its_directory(site, files):
    site.write(files.split())
    directory, url = PLACEHOLDER_MISTAKES[files]

    assert site.check("--extras", "store") == (1, [(directory, 0, "error", "placeholder")])
    assert site.status(url, extras={"store": 1}) == 500


def test_link_is_reported_as_never_found(site):
    site.write(["site.page.get.py", "site/plain.txt", "elsewhere/hook.py", "elsewhere/page.page.get.py"])
    _symlink_or_skip(site.directory / "site.hook.early.py", site.directory / "elsewhere" / "hook.py")
    _symlink_or_skip(site.directory / "site" / "linked", site.directory / "elsewhere")
    _symlink_or_skip(site.directory / "site" / "notes.txt", site.directory / "site" / "plain.txt")
    # beside the site, and named for another one
    _symlink_or_skip(site.directory / "other.hook.early.py", site.directory / "elsewhere" / "hook.py")

    assert site.check() == (
        1,
        [
            ("site.hook.early.py", 0, "error", "link"),
            ("site/linked", 0, "warning", "link"),
            ("site/notes.txt", 0, "warning", "link"),
        ],
    )
    assert site.status("/linked/page") == 404


def test_what_is_in_a_directory_and_not_in_its_listing_is_reported_as_a_link(site, monkeypatch):
    # as a link is, on a system where this account may make none
    site.write(["site.page.get.py", "site/about.page.get.py"])
    listdir = os.listdir
    monkeypatch.setattr(os, "listdir", lambda directory: [*listdir(directory), "site.hook.early.py", "about"])

    # each is reported in the one directory where it is named for something of the site
    assert site.check() == (1, [("site.hook.early.py", 0, "error", "link"), ("site/about", 0, "warning", "link")])


def test_error_handler_that_never_runs_is_an_error_and_one_that_abort_extra_may_need_a_warning(site):
    site.write(["site.404.py", "site.302.py", "site.0404.py", "site.299.py", "site.402.py", "site.page.get.py"])

    status, printed = site.command("check", "site")

    assert status == 1
    assert printed.splitlines()[1:-1] == [
        "site.0404.py: error: never runs: the handler of a 404 is looked for under the name .404.py [error-status]",
        "site.299.py: warning: never runs unless the abort_extra of get_app() gives 299 a class [error-status]",
        "site.302.py: error: never runs: a redirect runs no error handler [error-status]",
        "site.402.py: warning: never runs unless the abort_extra of get_app() gives 402 a class [error-status]",
    ]
    assert "0404" not in site.command("explain", "site", "GET", "/nothing")[1]


def test_name_that_is_not_what_it_looks_like_is_a_warning(site):
    site.write([
        "site.page.get.py",
        "site/admin.hook.early.py~",
        "site/admin.hook.middle.py",
        "site/about.page.G-T.py",
        "site/{user-id}.page.get.py",
        "site/.page.get.py",
        "site/notes.txt",
        "site/{user_id}.txt",
    ])

    status, printed = site.command("check", "site")

    assert status == 0
    assert [line.partition(" [")[0] for line in printed.splitlines() if ": warning: " in line] == [
        "site/.page.get.py: warning: is never reached: no URL has a segment named ''",
        "site/about.page.G-T.py: warning: is run for no request: a method is in lowercase letters, and 'G-T' is not",
        "site/admin.hook.early.py~: warning: is named like a handler file and is not one, so it never runs",
        "site/admin.hook.middle.py: warning: is named like a handler file and is not one, so it never runs",
        "site/{user-id}: warning: is not a placeholder: what is in the braces must be a Python identifier",
    ]
    assert site.status("/x") == 404


def test_name_with_a_hook_and_no_page_beside_a_placeholder_is_a_warning(site):
    site.write([
        "site/users/{user_id}.page.get.py",
        "site/users/admin.hook.early.py",
        "site/users/me.page.get.py",
        "site/users/search/by-name.page.get.py",
        "site/users/logo.png",
        "site/teams/{team_id}.404.py",
        "site/teams/admin.hook.early.py",
    ])

    status, printed = site.command("check", "site")

    assert status == 0
    assert [line for line in printed.splitlines() if ": warning: " in line] == [
        "site/users/admin: warning: /users/admin is a 404: this name takes it from {user_id}, and has no page [shadowed]"
    ]
    assert (site.status("/users/7"), site.status("/users/admin")) == (200, 404)
    assert "[shadowed]" in site.command("explain", "site", "GET", "/users/admin")[1]


def test_page_that_asks_for_the_remainder_is_a_warning(site):
    asks = "def main(response, remainder):\n    return response\n"
    site.write({"site/files.page.get.py": asks, "site/tree.tree.get.py": asks})

    assert site.check() == (0, [("site/files.page.get.py", 1, "warning", "remainder")])
    assert (site.status("/files/a"), site.status("/tree/a")) == (404, 200)


def test_file_server_with_nothing_to_send_or_with_the_whole_site_is_a_warning(site):
    site.write({
        "site.tree.get.py": FILE_SERVER,
        "site/assets.tree.get.py": FILE_SERVER,
        "site/assets/site.css": "",
        "site/gone.tree.get.py": FILE_SERVER,
        "site/logo.png.page.get.py": FILE_SERVER,
        "site/logo.png": "",
        "site/missing.png.page.get.py": FILE_SERVER,
        "site/assets.page.get.py": FILE_SERVER,
    })

    assert site.check() == (
        0,
        [
            ("site.tree.get.py", 0, "warning", "static-root"),
            ("site/assets.page.get.py", 0, "warning", "static"),
            ("site/gone.tree.get.py", 0, "warning", "static"),
            ("site/missing.png.page.get.py", 0, "warning", "static"),
        ],
    )
    assert [site.status(url) for url in ("/assets/site.css", "/logo.png", "/gone/x", "/missing.png", "/assets")] == [
        200,
        200,
        404,
        404,
        404,
    ]


def test_python_file_among_the_pages_that_is_no_handler_file_is_a_warning(site):
    site.write({
        "site.page.get.py": RETURNS,
        "site/helpers.py": "SECRET = 1\n",
        "site/assets.tree.get.py": FILE_SERVER,
        "site/assets/settings.py": "SECRET = 2\n",
        "site/assets/.cache/hidden.py": "SECRET = 3\n",
        # a file that a page is named for is there to be served, as python for the browser is
        "site/served/main.py.page.get.py": FILE_SERVER,
        "site/served/main.py": "print('in the browser')\n",
        # beside the webapp, where a module belongs
        "helpers.py": "SECRET = 4\n",
    })
    sent = "is no handler file, and the file server above it sends its source to whoever asks [module]"
    kept = "is no handler file, so it never runs: a module belongs beside the webapp [module]"

    status, printed = site.command("check", "site")

    assert status == 0
    assert printed.splitlines()[1:] == [
        f"site/assets/.cache/hidden.py: warning: {kept}",
        f"site/assets/settings.py: warning: {sent}",
        f"site/helpers.py: warning: {kept}",
        "Found 3 warnings.",
    ]
    client = site.client()
    assert client.get("/assets/settings.py").data.startswith(b"SECRET = 2")
    assert client.get("/served/main.py").status_code == 200
    assert [site.status(url) for url in ("/helpers.py", "/assets/.cache/hidden.py")] == [404, 404]
    # explain says it of the file that a URL names
    assert f"site/assets/settings.py: warning: {sent}" in site.command("explain", "site", "GET", "/assets/settings.py")[1]
    assert site.check("--ignore", "module") == (0, [])


def test_early_hook_that_answers_without_abort_is_a_warning_since_the_page_still_runs(site):
    answers = (
        "def main(request, response):\n    response.status_code = 200\n    if request.args:\n"
        '        return "no"\n    response.status_code = 403\n    return response\n'
    )
    site.write({"site.page.get.py": 'def main(response):\n    return "secret"\n', "site.hook.early.py": answers})

    assert site.check() == (0, [("site.hook.early.py", 4, "warning", "answer"), ("site.hook.early.py", 5, "warning", "answer")])
    client = site.client()
    assert [(each.status_code, each.data) for each in (client.get("/?x=1"), client.get("/"))] == [(200, b"secret"), (403, b"secret")]

    # one that calls abort() is taken to stop the request, as it does with the response that it set up
    site.write({"site.hook.early.py": "def main(response, abort):\n    response.status_code = 403\n    abort(response)\n"})

    assert site.check() == (0, [])
    assert client.get("/").data == b""


def test_state_at_the_top_of_a_handler_file_is_a_warning_since_it_starts_again_on_every_request(site):
    site.write({
        "site.page.get.py": "import functools\n\ncount = 0\nseen = {}\nlog = []\nTABLE = {'a': 1}\n\n\nclass Item:\n    pass\n\n\n"
        "@functools.cache\ndef helper():\n    return TABLE.get('a')\n\n\n"
        "def main(response):\n    global count\n    count += 1\n    seen[count] = Item()\n    log.append(count)\n"
        "    return str(count + helper())\n"
    })

    assert site.check() == (
        0,
        [
            ("site.page.get.py", 4, "warning", "state"),
            ("site.page.get.py", 5, "warning", "state"),
            ("site.page.get.py", 9, "warning", "state"),
            ("site.page.get.py", 14, "warning", "state"),
            ("site.page.get.py", 19, "warning", "state"),
        ],
    )
    client = site.client()
    assert client.get("/").data == client.get("/").data == b"2"


def test_handler_file_inside_the_directory_that_it_is_named_for_is_a_warning(site):
    site.write({
        # each of these is meant for the URL of its directory, and is one segment too deep
        "site/site.page.get.py": RETURNS,
        "site/users/users.page.get.py": RETURNS,
        "site/admin/admin.hook.early.py": "def main(abort): abort(403)\n",
        "site/admin/reports.page.get.py": RETURNS,
        # and these have no name before the kind of file
        "site/blog/page.get.py": RETURNS,
        "site/api/404.py": RETURNS,
        # beside its directory, as the files of /shop go
        "site/shop.page.get.py": RETURNS,
        "site/shop/cart.page.get.py": RETURNS,
    })

    status, printed = site.command("check", "site")

    assert (status, [(m["path"], m["code"]) for m in FINDING.finditer(printed)]) == (
        0,
        [
            ("site/admin/admin", "inside"),
            ("site/api/404.py", "filename"),
            ("site/blog/page.get.py", "filename"),
            ("site/site", "inside"),
            ("site/users/users", "inside"),
        ],
    )
    assert (
        "site/admin/admin: warning: names /admin/admin, and not /admin: the files of /admin go beside the "
        "directory admin, so its hook runs for /admin/admin alone [inside]" in printed
    )
    assert (
        "site/blog/page.get.py: warning: has no name, so it never runs: the file for /blog is blog.page.get.py, "
        "beside the directory blog [filename]" in printed
    )
    assert [site.status(url) for url in ("/", "/site", "/users", "/users/users", "/blog", "/shop/cart")] == [
        404,
        200,
        404,
        200,
        404,
        200,
    ]
    # the hook guards none of the section that it was meant for
    assert (site.status("/admin/reports"), site.status("/admin/admin")) == (200, 403)


def test_early_hook_that_puts_a_body_on_the_response_without_abort_is_a_warning(site):
    puts = (
        "def main(request, response):\n    if request.args:\n        response.data = 'Sign in first'\n"
        "    else:\n        response.set_data(b'Sign in')\n    return response\n"
    )
    site.write({"site.page.get.py": 'def main(response):\n    return "secret"\n', "site.hook.early.py": puts})

    assert site.check() == (0, [("site.hook.early.py", 3, "warning", "answer"), ("site.hook.early.py", 5, "warning", "answer")])
    client = site.client()
    assert (client.get("/?x=1").data, client.get("/").data) == (b"secret", b"secret")


def test_bytecode_that_python_caches_among_the_pages_is_left_out(site):
    # as python -m compileall leaves it
    site.write(["site.page.get.py", "site/users/{user_id}.page.get.py", "site/helpers.page.get.py"])
    site.write({
        "site/__pycache__/helpers.page.get.cpython-312.pyc": "",
        "site/users/__pycache__/{user_id}.page.get.cpython-312.pyc": "",
    })

    assert site.check() == (0, [])
    assert site.status("/__pycache__/helpers.page.get.cpython-312.pyc") == 404


def test_page_named_index_is_a_warning_since_it_serves_a_url_of_its_own(site):
    site.write(["site/docs/index.page.get.py", "site/index.html"])

    assert site.check() == (0, [("site/docs/index", 0, "warning", "index")])
    assert (site.status("/docs"), site.status("/docs/index")) == (404, 200)


def test_placeholder_used_as_a_number_is_a_warning_since_it_is_a_str(site):
    site.write({
        "site/users/{user_id}.page.get.py": "def main(response, user_id):\n    return 'seven' if user_id == 7 else response\n",
        "site/pages/{page}.page.get.py": "def main(page):\n    return str(page + 1)\n",
        "site/items/{item_id}.page.get.py": "def main(item_id):\n    item_id = int(item_id)\n    return str(item_id + 1)\n",
    })

    assert site.check() == (
        0,
        [
            ("site/items/{item_id}.page.get.py", 2, "warning", "number"),
            ("site/pages/{page}.page.get.py", 2, "warning", "placeholder-str"),
            ("site/users/{user_id}.page.get.py", 2, "warning", "placeholder-str"),
        ],
    )
    assert [site.status(url) for url in ("/users/7", "/pages/1", "/items/1", "/items/a")] == [200, 500, 200, 500]


def test_redirect_to_a_url_with_escapes_is_held_against_the_page_that_it_names(site):
    site.write({"site/\u00fcber.page.get.py": RETURNS, "site/old.page.get.py": 'def main(abort):\n    abort(302, "/%C3%BCber?x=1")\n'})

    assert site.check() == (0, [])
    assert site.client().get("/old", follow_redirects=True).status_code == 200


def test_redirect_with_no_url_among_other_arguments_is_an_error(site):
    site.write({
        "site.page.get.py": 'def main(abort):\n    abort(302, description="moved")\n',
        "site/options.page.get.py": 'OPTIONS = {"location": "/"}\n\n\ndef main(abort):\n    abort(302, **OPTIONS)\n',
    })

    assert site.check() == (1, [("site.page.get.py", 2, "error", "redirect")])
    assert (site.status("/"), site.status("/options")) == (500, 302)


def test_redirect_to_where_no_page_is_or_to_where_the_request_says_is_a_warning(site):
    site.write({
        "site/new.page.get.py": RETURNS,
        "site/old.page.get.py": 'def main(request, abort):\n    if request.args:\n        abort(301, "/new/")\n'
        '    if request.cookies:\n        abort(302, location="/gone?x=1")\n    abort(302, "/new")\n',
        "site/away.page.get.py": 'def main(abort):\n    abort(302, "https://example.com/gone/")\n',
        "site/login.page.get.py": 'def main(request, abort):\n    if request.args:\n        abort(302, request.args.get("next") or "/")\n'
        '    abort(302, f"{request.cookies[\'next\']}")\n',
        "site/back.page.get.py": 'from urllib.parse import quote\n\n\ndef main(request, abort):\n    abort(302, "/login?next=" + quote(request.path))\n',
    })

    assert site.check() == (
        0,
        [
            ("site/login.page.get.py", 3, "warning", "open-redirect"),
            ("site/login.page.get.py", 4, "warning", "open-redirect"),
            ("site/old.page.get.py", 3, "warning", "location"),
            ("site/old.page.get.py", 5, "warning", "location"),
        ],
    )
    client = site.client()
    assert client.get("/old?x=1", follow_redirects=True).status_code == 404
    assert client.get("/login?next=//evil.example").headers["Location"] == "//evil.example"
    assert [client.get(url).status_code for url in ("/old", "/away", "/back")] == [302, 302, 302]
    client.set_cookie("next", "/new")
    assert [client.get(url).status_code for url in ("/old", "/login")] == [302, 302]


def test_tree_handler_that_reads_nothing_of_the_path_is_a_warning(site):
    site.write({
        "site/files.tree.get.py": 'def main(response):\n    return "a file"\n',
        "site/docs.tree.get.py": "def main(response, remainder, abort):\n    if remainder:\n        abort(404)\n    return response\n",
        "site/paths.tree.get.py": "def main(request):\n    return request.path\n",
        "site/helped.tree.get.py": "def answer(request):\n    return request.path\n\n\ndef main(request):\n    return answer(request)\n",
    })

    assert site.check() == (0, [("site/files.tree.get.py", 1, "warning", "tree")])
    assert [site.status(url) for url in ("/files/no/such/file", "/docs", "/docs/x", "/paths/a", "/helped/a")] == [200, 200, 404, 200, 200]


def test_cache_control_that_an_error_keeps_is_a_warning(site):
    site.write({
        "site.hook.late.py": 'def main(response):\n    response.headers["Cache-Control"] = "public, max-age=600"\n    return response\n',
        "site/a.page.get.py": "def main(request, response, abort):\n    response.cache_control.max_age = 60\n    if request.args:\n"
        "        abort(404)\n    return response\n",
        "site/b.page.get.py": 'def main(response):\n    response.headers.set("Cache-Control", "no-store")\n    return response\n',
        "site/c.page.get.py": "def main(response):\n    response.cache_control.public = True\n    return response\n",
        "site/d.page.get.py": "def main(request, response, abort):\n    if request.args:\n        response.cache_control.max_age = 60\n"
        "        response.data = 'x'\n        return response\n    abort(404)\n",
        # set in the else of an if, with the abort() in the if, or in a case of a match: neither can follow it
        "site/e.page.get.py": "def main(request, response, abort):\n    if not request.args:\n        abort(404)\n    else:\n"
        "        response.cache_control.max_age = 60\n        response.data = 'x'\n    return response\n",
        "site/h.page.get.py": "def main(request, response, abort):\n    match request.args.get('k'):\n        case 'a':\n"
        "            response.cache_control.max_age = 60\n            response.data = 'a'\n        case _:\n"
        "            abort(404)\n    return response\n",
        # set in a handler of a try, after which only its return comes
        "site/i.page.get.py": "def main(request, response):\n    try:\n        response.data = request.args['k']\n"
        "    except KeyError:\n        response.cache_control.max_age = 60\n        response.data = 'none'\n    return response\n",
        # the second Cache-Control, which an abort() can follow
        "site/f.page.get.py": "def main(request, response, abort):\n    if request.args.get('fresh'):\n"
        "        response.cache_control.max_age = 600\n        return response\n    response.cache_control.max_age = 60\n"
        "    if request.args.get('missing'):\n        abort(404)\n    return response\n",
        "site/j.page.get.py": "def main(request, response, abort):\n    response.headers.set('Cache-Control', 'public, max-age=60')\n"
        "    if request.args:\n        abort(404)\n    return response\n",
        # an error before the return of a try's body leads to its handler
        "site/k.page.get.py": "def main(request, response, abort):\n    try:\n        response.cache_control.max_age = 60\n"
        "        response.data = request.args['k']\n        return response\n    except KeyError:\n        abort(404)\n",
        # the else of a loop runs once it has ended
        "site/l.page.get.py": "def main(request, response, abort):\n    for each in request.args.getlist('k'):\n"
        "        response.cache_control.max_age = 60\n        if each == 'a':\n            return response\n    else:\n"
        "        abort(404)\n",
        # a break goes on after its loop, and past its else; a continue can run the loop out, and so into its else
        "site/m.page.get.py": "def main(request, response, abort):\n    for each in request.args.getlist('k'):\n"
        "        if each == 'a':\n            response.cache_control.max_age = 60\n            response.data = each\n"
        "            break\n    else:\n        abort(404)\n    return response\n",
        "site/n.page.get.py": "def main(request, response, abort):\n    for each in request.args.getlist('k'):\n"
        "        if each == 'a':\n            response.cache_control.max_age = 60\n            continue\n"
        "        return response\n    else:\n        abort(404)\n",
        # a break in the else of a loop leaves the loop around it, so the abort() later in that one cannot follow
        "site/o.page.get.py": "def main(request, response, abort):\n    for group in request.args.getlist('g'):\n"
        "        for each in group.split(','):\n            if each == 'stop':\n                break\n        else:\n"
        "            response.cache_control.max_age = 60\n            break\n        if 'bad' in group:\n"
        "            abort(404)\n    return response\n",
        # set in the body of a try, whose handler an error in the body leads to
        "site/g.page.get.py": "def main(request, response, abort):\n    try:\n        response.cache_control.max_age = 60\n"
        "        response.data = request.args['k']\n    except KeyError:\n        abort(404)\n    return response\n",
        # an error handler says for itself how long its error may be kept
        "site.404.py": "def main(response):\n    response.cache_control.max_age = 60\n    return response\n",
    })

    kept = [
        ("site/a.page.get.py", 2, "warning", "cache"),
        ("site/f.page.get.py", 5, "warning", "cache"),
        ("site/g.page.get.py", 3, "warning", "cache"),
        ("site/j.page.get.py", 2, "warning", "cache"),
        ("site/k.page.get.py", 3, "warning", "cache"),
        ("site/l.page.get.py", 3, "warning", "cache"),
        ("site/n.page.get.py", 4, "warning", "cache"),
    ]
    assert site.check() == (0, [("site.hook.late.py", 2, "warning", "cache"), *kept])
    client = site.client()
    assert client.get("/a?x=1").headers["Cache-Control"] == "public, max-age=600"
    assert [client.get(url).status_code for url in ("/a", "/b", "/c", "/d?x=1")] == [200, 200, 200, 200]
    pages = ("/e?x=1", "/e", "/h?k=a", "/h", "/i?k=a", "/i", "/f?fresh=1", "/f?missing=1", "/f", "/g?k=a", "/g", "/j", "/j?x=1")
    assert [client.get(url).status_code for url in pages] == [200, 404, 200, 404, 200, 200, 200, 404, 200, 200, 404, 200, 404]
    pages = ("/k?k=a", "/k", "/l?k=a", "/l?k=b", "/l", "/m?k=a", "/m?k=b", "/m", "/n?k=a", "/n?k=b", "/n")
    assert [client.get(url).status_code for url in pages] == [200, 404, 200, 404, 404, 200, 404, 404, 404, 200, 404]
    pages = ("/o?g=a", "/o?g=stop,bad", "/o?g=stop", "/o")
    assert [client.get(url).status_code for url in pages] == [200, 404, 200, 200]

    # a late hook that looks at the status first
    site.write({"site.hook.late.py": "def main(response):\n    if response.status_code == 200:\n        response.cache_control.public = True\n    return response\n"})

    assert site.check() == (0, kept)
    assert "public" not in client.get("/a?x=1").headers.get("Cache-Control", "")
    assert "public" in client.get("/c").headers["Cache-Control"]
    # the abort() of a page that sets its Cache-Control only where it returns, which the 404 handler answers
    assert client.get("/d").status_code == 404


def test_cache_control_that_no_abort_follows_is_no_warning_in_a_main_that_falls_off(site):
    site.write({"site.page.get.py": "def main(response):\n    response.cache_control.max_age = 60\n    response.data = 'x'\n"})

    assert site.check() == (1, [("site.page.get.py", 3, "error", "return")])
    assert site.status("/") == 500


def test_async_def_where_a_plain_function_is_needed_is_an_error(site):
    site.write({
        "site/close.page.get.py": "async def close():\n    pass\n\n\ndef main(response):\n    response.call_on_close(close)\n"
        "    @response.call_on_close\n    async def tidy():\n        pass\n    return response\n",
        # what the async generator would make is never asked for, so coverage is not asked of it
        "site/stream.page.get.py": 'async def chunks(): yield "a"  # pragma: no cover\n\n\ndef main(response):\n'
        "    response.response = chunks()\n    return response\n",
        "site/plain.page.get.py": 'def main(response):\n    response.response = (each for each in "ab")\n    return response\n',
        "site/looped.page.get.py": "async def main(response, source):\n    response.response = (x async for x in source)\n    return response\n",
    })

    assert site.check("--extras", "source") == (
        1,
        [
            ("site/close.page.get.py", 6, "error", "async"),
            ("site/close.page.get.py", 8, "error", "async"),
            ("site/looped.page.get.py", 2, "error", "async"),
            ("site/stream.page.get.py", 5, "error", "async"),
        ],
    )
    assert (site.status("/stream"), site.client().get("/plain").data) == (500, b"ab")


def test_e_where_it_is_always_none_is_a_warning(site):
    asks = "def main(response, e=None):\n    return response\n"
    site.write({"site.page.get.py": asks, "site.hook.early.py": asks, "site.hook.late.py": asks, "site.404.py": asks})

    assert site.check() == (0, [("site.hook.early.py", 1, "warning", "exception"), ("site.page.get.py", 1, "warning", "exception")])


def test_cookie_that_is_set_without_its_protections_is_a_warning(site):
    site.write({
        "site.page.get.py": "def main(response, options):\n"
        '    response.set_cookie("theme", "dark", secure=True)\n'
        '    response.set_cookie("session", "x", httponly=True, secure=True, samesite="Lax")\n'
        '    response.set_cookie("a", "b", None, None, "/", None, True, True, "Lax")\n'
        '    response.set_cookie("c", "d", **options)\n'
        "    return response\n"
    })

    status, printed = site.command("check", "site", "--extras", "options")

    assert status == 0
    assert "site.page.get.py:2: warning: set_cookie() is called without httponly, samesite [cookie]" in printed
    assert len(FINDING.findall(printed)) == 1


def test_ignored_code_is_left_out_of_the_findings_and_of_the_exit_status(site):
    site.write({"site.page.get.py": "def main(response):\n    return\n", "site.402.py": RETURNS})

    assert site.check()[0] == 1
    assert site.check("--ignore", "return") == (0, [("site.402.py", 0, "warning", "error-status")])
    assert site.check("--ignore", " return , error-status") == (0, [])
    assert site.command("check", "site", "--ignore", "return,error-status,") == (
        0,
        "Read 2 handler files of site.\nFound nothing wrong.\n",
    )
    assert site.command("check", "site", "--ignore", "error-status")[1].endswith("Found 1 error.\n")
    assert site.write(["site.507.py"]).command("check", "site")[1].endswith("Found 1 error, 2 warnings.\n")


@pytest.mark.parametrize(
    "arguments",
    [
        ["check", "site", "--ignore", "returns"],
        ["check", "nothing"],
        ["check", "site/nothing"],
        ["check", "nowhere/site"],
        ["check", os.sep],
        ["explain", "site", "GET"],
        ["check", "site", "--openapi", "nothing.json"],
        ["check", "site", "--openapi", "site.page.get.py"],
        ["check", "site", "--openapi", "list.json"],
        ["check", "site", "--openapi", "paths.json"],
        # a script whose webapp only running it would tell
        ["check", "table.py"],
        ["check", "environment.py"],
        ["check", "above.py"],
        ["check", "two.py"],
        ["check", "nothing.py"],
        ["check", "aborts.py"],
        ["explain", "lambda.py", "GET", "/"],
        [],
    ],
)
def test_arguments_that_cannot_be_used_exit_with_2(site, arguments):
    site.write({"site.page.get.py": RETURNS, "list.json": "[]", "paths.json": '{"paths": {"/": {"get": 1}}}'})
    site.write({
        "table.py": app_script('SITES = {"a": ("webapps", "a")}\n\n\ndef app_map(request):\n    return SITES[request.host]'),
        "environment.py": app_script('import os\n\n\ndef app_map(request):\n    return os.environ["WEBAPPS"], "site"'),
        "above.py": app_script('import os\n\n\ndef app_map(request):\n    return pathlib.Path(os.environ["APP"]).parent, "site"'),
        "two.py": app_script('def app_map(request):\n    if request.args:\n        return HERE, "site"\n    return HERE, "other"'),
        "nothing.py": "import cylinder\n",
        "aborts.py": app_script("def app_map(abort):\n    abort(404)"),
        "lambda.py": "import cylinder\n\napp = cylinder.get_app(lambda request: ('.', 'site'))\n",
    })

    with pytest.raises(SystemExit) as exit_of:
        cylinder_cli.main(arguments)

    assert exit_of.value.code == 2
    assert "error: " in site.capsys.readouterr().err


def test_webapp_with_no_path_from_the_working_directory_is_printed_with_its_whole_path(site, monkeypatch):
    site.write({"webapps/site.page.get.py": RETURNS, "main.py": app_script(SITE_MAP.replace("HERE", 'HERE / "webapps"'))})

    def other_drive(path, start=os.curdir):
        raise ValueError("path is on mount 'D:', start on mount 'C:'")

    # as windows has no relative path from one drive to another
    monkeypatch.setattr(os.path, "relpath", other_drive)
    status, printed = site.command("check", "main.py")

    assert (status, printed.splitlines()[0]) == (0, f"Read 1 handler file of {(site.directory / 'webapps' / 'site').as_posix()}.")


def test_webapp_outside_the_working_directory_is_printed_with_its_whole_path(site, monkeypatch):
    webapps = site.directory / "srv" / "webapps"
    script = app_script(f'def app_map(request):\n    return {str(webapps)!r}, "site"')
    site.write({"srv/webapps/site.page.get.py": RETURNS, "project/main.py": script})
    monkeypatch.chdir(site.directory / "project")

    status, printed = site.command("check", "main.py")

    assert (status, printed.splitlines()[0]) == (0, f"Read 1 handler file of {(webapps / 'site').as_posix()}.")


def test_file_that_cannot_be_read_exits_with_2_and_says_which(site, monkeypatch):
    site.write(["site.page.get.py"])

    def refuse(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied", path)

    # as for a file that another user owns, or one that windows has locked
    monkeypatch.setattr(cylinder_cli, "open", refuse, raising=False)
    with pytest.raises(SystemExit) as exit_of:
        cylinder_cli.main(["check", "site"])

    assert exit_of.value.code == 2
    assert re.search(r"error: .*Permission denied.*site\.page\.get\.py", site.capsys.readouterr().err)


def test_site_can_be_named_from_inside_it_and_with_a_slash_after_it(site, monkeypatch):
    site.write(["site.page.get.py", "site/about.page.get.py"])

    assert site.command("check", "site" + os.sep)[1].startswith("Read 2 handler files of site.")
    assert site.command("check", str(site.directory / "site"))[0] == 0

    monkeypatch.chdir(site.directory / "site")
    status, printed = site.command("explain", ".", "GET", "/about")

    assert status == 0
    assert f"  page        {site.directory.as_posix()}/site/about.page.get.py  main(response)" in printed


def test_no_file_of_the_webapp_is_run_and_nothing_is_written(site):
    runs = "import pathlib\n\npathlib.Path(__file__ + '.ran').write_text('ran')\n\n\n" + RETURNS
    site.write(dict.fromkeys([*ROUTED, "site/api/users.page.get.py"], runs))
    site.write({"api.json": json.dumps({"paths": {"/api/users": {"get": {}}}})})
    before = sorted(path.relative_to(site.directory).as_posix() for path in site.directory.rglob("*"))

    site.write({"app.py": runs.replace(RETURNS, app_script(SITE_MAP))})
    before = sorted(path.relative_to(site.directory).as_posix() for path in site.directory.rglob("*"))

    assert site.command("check", "site", "--openapi", "api.json")[0] == 1
    assert site.command("check", "app.py")[0] in (0, 1)
    for method, path in REQUESTS:
        site.command("explain", "site", method, path)
        site.command("explain", "app.py", method, path)

    assert sorted(path.relative_to(site.directory).as_posix() for path in site.directory.rglob("*")) == before


@pytest.mark.parametrize("name", sorted({path.name.split(".")[0] for path in (REPO / "test_sites").iterdir()}))
def test_every_site_of_the_test_suite_can_be_checked(site, monkeypatch, name):
    monkeypatch.chdir(REPO)

    status, printed = site.command("check", f"test_sites/{name}")

    assert status in (0, 1)
    assert re.search(r"^Read \d+ handler files? of test_sites/", printed)


# What is wrong in the code of a file, whatever it is served for


def _fails_at(source, line):
    """Return the source of a file that fails at a line, with coverage told that what follows is not run."""
    lines = source.splitlines(keepends=True)
    after = [each.replace("\n", "  # pragma: no cover\n") if each.strip() else each for each in lines[line:]]
    return "".join([*lines[:line], *after])


# Each has one name that nothing defines, and is a 500.
UNDEFINED = {
    "def main(response):\n    response.data = json.dumps({})\n    return response\n": (2, "json"),
    "def main(request):\n    return f'hello {usr}'\n": (2, "usr"),
    "def main(response):\n    def helper():\n        return totl\n\n    return helper() or response\n": (3, "totl"),
    "def main(request):\n    try:\n        return missing\n    except KeyError:\n"
    "        return 'x'\n": (3, "missing"),
    "@cached\ndef helper():\n    pass\n\n\n" + RETURNS: (1, "cached"),
}


@pytest.mark.parametrize("source", UNDEFINED)
def test_name_that_nothing_in_the_file_defines_is_an_error(site, source):
    line, name = UNDEFINED[source]
    site.write({"site.page.get.py": _fails_at(source, line)})

    status, printed = site.command("check", "site")

    assert (status, [m.groups() for m in FINDING.finditer(printed)]) == (
        1,
        [("site.page.get.py", str(line), "error", "undefined")],
    )
    assert f" {name}," in printed
    assert site.status("/") == 500


def test_name_that_nothing_defines_is_one_error_however_often_it_is_used(site):
    site.write({"site.page.get.py": "def main(response):\n    return usr or usr\n"})

    assert site.check() == (1, [("site.page.get.py", 2, "error", "undefined")])


# Every name is defined in some way that python has, or may be.
DEFINED = (
    "import os.path\nimport json as codec\nfrom pathlib import Path\n\nHERE = Path(__file__).parent\n\n\n"
    "class Mark:\n    where = __qualname__\n\n\n"
    "def helper(first, /, second=1, *rest, third=2, **more):\n"
    "    global count\n    count = 1\n    return first, second, rest, third, more, __class__ if rest else None\n\n\n"
    "def main(request, response):\n    with open(HERE / 'site.page.get.py') as file:\n        first, *others = file\n"
    "    for number, line in enumerate(others):\n        size = number + len(line)\n"
    "    try:\n        int(first)\n    except ValueError as error:\n        codec.dumps(str(error))\n"
    "    match [size, {'a': 1, 'b': 2}]:\n        case [int() as whole, {'a': one, **left}]:  # pragma: no branch\n"
    "            whole, one, left\n    match others:\n        case [head, *tail]:  # pragma: no branch\n            head, tail\n"
    "    if (found := [each for each in tail if each]):  # pragma: no branch\n        found, helper(1), count, os.path, Mark.where\n"
    "    try:\n        unicode\n    except (NameError, AttributeError):\n        pass\n"
    "    return (lambda given: given)(response)\n"
)


def test_name_that_is_defined_in_any_way_is_no_warning(site):
    site.write({"site.page.get.py": DEFINED})

    assert site.check("--ignore", "state") == (0, [])
    # helper() asks for the __class__ that only a method has, in a branch that is not run
    assert site.status("/") == 200


@pytest.mark.parametrize(
    "source",
    [
        "from os.path import *\n\n\ndef main():\n    return join('a', 'b')\n",
        "globals()['greeting'] = 'hello'\n\n\ndef main():\n    return greeting\n",
        "exec('greeting = 1')\n\n\ndef main():\n    return str(greeting)\n",
    ],
)
def test_name_that_only_running_the_file_would_define_is_no_warning(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [])
    assert site.status("/") == 200


def test_name_that_gettext_installs_for_every_file_is_no_warning(site, monkeypatch):
    # as gettext.install() does
    monkeypatch.setattr(builtins, "_", str, raising=False)
    site.write({"site.page.get.py": "def main():\n    return _('hello')\n"})

    assert site.check() == (0, [])
    assert site.status("/") == 200


def test_type_parameter_is_a_name_that_is_defined(site):
    if sys.version_info < (3, 12):
        pytest.skip("python has had this syntax since 3.12")
    site.write({"site.page.get.py": "def same[T](value: T) -> T:\n    return value\n\n\ndef main(response):\n    return same(response)\n"})

    assert site.check() == (0, [])
    assert site.status("/") == 200


# Each asks request or response for a name that Werkzeug does not have, and that something else may have set.
NO_SUCH_ATTRIBUTE = {
    "def main(request, response):\n    response.data = request.params['q']\n    return response\n": (2, 500),
    "def main(request):\n    return request.arguments['q']\n": (2, 500),
    "def main(request, response):\n    request.count += 1\n    return response\n": (2, 500),
    "def main(request, response):\n    request.user = 'me'\n    return response\n": (2, 200),
    "def main(request):\n    return request.user if hasattr(request, 'user') else 'nobody'\n": (2, 200),
    "def main(response):\n    response.set_header('X-A', 'b')\n    return response\n": (2, 500),
    "def main(response):\n    response.body = 'hello'\n    return response\n": (2, 200),
}


@pytest.mark.parametrize("source", NO_SUCH_ATTRIBUTE)
def test_attribute_that_werkzeug_does_not_have_is_a_warning(site, source):
    line, status = NO_SUCH_ATTRIBUTE[source]
    site.write({"site.page.get.py": _fails_at(source, line)})

    assert site.check() == (0, [("site.page.get.py", line, "warning", "attribute")])
    assert site.status("/") == status


def test_value_that_a_hook_keeps_on_the_request_is_a_warning_that_names_the_place_for_it(site):
    site.write({"cylinder_main.py": app_script(SITE_MAP), "site/b.page.get.py": RETURNS})
    site.write({"site.hook.early.py": "def main(request, response):\n    request.user = 'me'\n    return response\n"})

    status, printed = site.command("check")

    assert (status, [m.groups() for m in FINDING.finditer(printed)]) == (
        0,
        [("site.hook.early.py", "2", "warning", "attribute")],
    )
    assert "request.user" in printed and "an extra from app_map()" in printed
    # it is the same whichever files are read
    assert FINDING.findall(site.command("explain", "GET", "/b")[1]) == FINDING.findall(printed)
    assert site.served("cylinder_main.py", "/b") == 200


def test_attribute_that_app_map_asks_the_request_for_is_held_to_what_it_has(site):
    site.write({"cylinder_main.py": app_script('def app_map(request):\n    return HERE, "site", {"g": request.hostname}')})
    site.write(["site.page.get.py"])

    assert site.check(app=None) == (0, [("cylinder_main.py", 9, "warning", "attribute")])
    assert site.served("cylinder_main.py", "/") == 500


@pytest.mark.parametrize(
    "source",
    [
        # another response than the one of the request
        "from types import SimpleNamespace\n\n\ndef main(response):\n    response = SimpleNamespace(ok='yes')\n"
        "    return response.ok\n",
        "from os import path as request\n\n\ndef main():\n    return request.join('a', 'b')\n",
        "from types import SimpleNamespace as cylinder\n\n\ndef main():\n    return cylinder(size='1').size\n",
        "import cylinder\n\ncylinder = cylinder.__class__('x')\ncylinder.size = '1'\n\n\n"
        "def main():\n    return cylinder.size\n",
        "from cylinder import *\n\n\ndef main():\n    return static_file.__name__\n",
        "import cylinder\n\n\ndef main():\n    return cylinder.__version__\n",
        "def main(request):\n    return getattr(request, 'user', 'nobody')\n",
        "def main(key=lambda response: response.size):\n    return 'x'\n",
        # a name that only some releases of Cylinder have
        "try:\n    from cylinder import new_name\nexcept ImportError:\n    new_name = None\n\n\n"
        "def main():\n    return str(new_name)\n",
        "try:\n    from cylinder import new_name as name\nexcept ImportError:\n    name = None\n\n\n"
        "def main():\n    return str(name)\n",
        "import cylinder\n\n\ndef main():\n    try:\n        return cylinder.new_name\n"
        "    except AttributeError:\n        return 'x'\n",
        "import cylinder\n\n\ndef main():\n    return cylinder.new_name if hasattr(cylinder, 'new_name') else 'x'\n",
    ],
)
def test_attribute_of_anything_else_is_no_warning(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [])
    assert site.status("/") == 200


# Each except takes the 404 that abort() raises in its try, so that the client gets something else.
ABORT_CAUGHT = {
    "    except Exception:\n        response.data = 'x'\n": 200,
    "    except:\n        response.data = 'x'\n": 200,
    "    except (KeyError, BaseException):\n        response.data = 'x'\n": 200,
    "    except Exception as error:\n        raise RuntimeError('failed') from error\n": 500,
    "    except KeyError:  # pragma: no cover\n        pass\n    except Exception:\n        abort(500)\n": 500,
    # one that raises an error of HTTP does not take one
    "    except KeyError:  # pragma: no cover\n        raise NotFound()\n    except Exception:\n        abort(500)\n": 500,
}
IN_A_TRY = "def main(request, response, abort):\n    try:\n        if not request.args:\n            abort(404)\n"


@pytest.mark.parametrize("handler", ABORT_CAUGHT)
def test_except_that_takes_what_abort_raises_is_a_warning(site, handler):
    source = f"from werkzeug.exceptions import NotFound\n\n\n{IN_A_TRY}{handler}    return response\n"
    site.write({"site.page.get.py": source})
    line = max(number for number, text in enumerate(source.splitlines(), 1) if text.startswith("    except"))

    assert site.check("--ignore", "unused") == (0, [("site.page.get.py", line, "warning", "abort-caught")])
    assert (site.status("/"), site.status("/?x=1")) == (ABORT_CAUGHT[handler], 200)


@pytest.mark.parametrize(
    "handler",
    [
        "    except KeyError:  # pragma: no cover\n        pass\n",
        "    except Exception:\n        print('failed')\n        raise\n",
        "    except Exception as error:\n        raise error\n",
        "    except HTTPException:\n        raise\n    except Exception:  # pragma: no cover\n        pass\n",
        "    except NotFound:\n        raise\n    except Exception:  # pragma: no cover\n        pass\n",
        "    except (KeyError, exceptions.NotFound):\n        raise\n    except Exception:  # pragma: no cover\n        pass\n",
        "    except HTTPRedirect:  # pragma: no cover\n        raise\n    except HTTPException:\n        raise\n",
        "    except Exception as error:\n        if isinstance(error, HTTPException):  # pragma: no branch\n"
        "            abort(error.code)\n",
        "    finally:\n        print('done')\n",
    ],
)
def test_except_that_lets_an_abort_through_or_means_to_take_it_is_no_warning(site, handler):
    imports = "from cylinder import HTTPRedirect\nfrom werkzeug import exceptions\nfrom werkzeug.exceptions import HTTPException, NotFound\n"
    source = f"{imports}\n\n{IN_A_TRY}{handler}    return response\n"
    site.write({"site.page.get.py": source})

    assert site.check("--ignore", "unused") == (0, [])
    assert (site.status("/"), site.status("/?x=1")) == (404, 200)


@pytest.mark.parametrize(
    ("inner", "lines", "status"),
    [
        ("except HTTPException:\n            response.data = 'x'\n", [], 200),
        ("except Exception:\n            response.data = 'x'\n", [8], 200),
        ("except HTTPException:\n            raise\n", [10], 500),
        ("finally:\n            response.data = 'x'\n", [10], 500),
    ],
)
def test_abort_counts_for_the_except_that_it_reaches_and_for_no_other(site, inner, lines, status):
    source = (
        "from werkzeug.exceptions import HTTPException\n\n\ndef main(response, abort):\n    try:\n        try:\n"
        f"            abort(404)\n        {inner}    except Exception:  # pragma: no cover\n        abort(500)\n"
        "    return response  # pragma: no cover\n"
    )
    site.write({"site.page.get.py": source})

    options = ("--ignore", "unused,unreachable")
    assert site.check(*options) == (0, [("site.page.get.py", line, "warning", "abort-caught") for line in lines])
    assert site.status("/") == status


def test_except_around_code_that_does_not_abort_is_no_warning(site):
    quiet = (
        "def main(request, response, abort):\n    try:\n        number = int(request.args.get('x', ''))\n"
        "    except Exception:\n        abort(404)\n    return str(number)\n"
    )
    site.write({"site.page.get.py": quiet})

    assert site.check() == (0, [])
    assert (site.status("/"), site.status("/?x=1")) == (404, 200)


@pytest.mark.parametrize(
    ("body", "line"),
    [
        ("    total = 3\n", 2),
        ("    total: int = 3\n", 2),
        ("    total = 3\n    total = 4\n", 2),
        ("    if response:  # pragma: no branch\n        total = 3\n", 3),
        ("    def helper():\n        total = 3\n\n    helper()\n", 3),
    ],
)
def test_variable_that_is_set_and_never_read_is_a_warning(site, body, line):
    site.write({"site.page.get.py": f"def main(response):\n{body}    return response\n"})

    assert site.check() == (0, [("site.page.get.py", line, "warning", "unused")])
    assert site.status("/") == 200


@pytest.mark.parametrize(
    "body",
    [
        # for a reader, read by a def inside, by a name of the outer one, by all of the names, and by code in a str
        "    _total = 3\n",
        "    total = 3\n    (lambda: total)()\n",
        "    total = 3\n    del total\n",
        "    total = 3\n\n    def helper():\n        nonlocal total\n        total = 4\n\n    helper()\n",
        "    total = 3\n    print(locals())\n",
        "    total = 3\n    eval('total')\n",
        "    total: int\n",
        "    first, second = 1, 2\n    print(first)\n",
        "    for each in (1, 2):\n        pass\n",
    ],
)
def test_variable_that_may_be_read_or_is_not_only_set_is_no_warning(site, body):
    site.write({"site.page.get.py": f"def main(response):\n{body}    return response\n"})

    assert site.check() == (0, [])
    assert site.status("/") == 200


def branches(count, name="main"):
    """Return a def with a complexity of count: one, and one more for each if."""
    ifs = "".join(f"    if request.args.get('a{number}'):  # pragma: no cover\n        pass\n" for number in range(count - 1))
    return f"def {name}(request, response):\n{ifs}    return response\n"


def test_function_that_is_over_the_limit_of_complexity_is_a_warning(site):
    site.write({"site.page.get.py": branches(15), "site.hook.early.py": f"{branches(16, 'helper')}\n\nmain = helper\n"})

    status, printed = site.command("check", "site")

    assert (status, [m.groups() for m in FINDING.finditer(printed)]) == (
        0,
        [("site.hook.early.py", "1", "warning", "complexity")],
    )
    assert "helper() has a complexity of 16" in printed
    assert site.status("/") == 200


def test_complexity_counts_each_way_that_code_can_go_and_not_the_defs_inside(site):
    # 14 of the ways are an if, and the def inside has 14 of its own
    more = (
        "    for each in ():  # pragma: no cover\n        pass\n",
        "    while request.args:  # pragma: no cover\n        break\n",
        "    try:\n        pass\n    except KeyError:  # pragma: no cover\n        pass\n",
        "    match request.args:\n        case None:  # pragma: no cover\n            pass\n        case _:\n            pass\n",
    )
    helper = branches(15, "helper").replace(":\n", ":  # pragma: no cover\n", 1)
    inside = "".join(f"    {line}\n" for line in helper.splitlines())
    for number, way in enumerate(more):
        site.write({f"site/{number}.page.get.py": branches(15).replace("    return", f"{way}{inside}    return")})

    assert site.check() == (0, [(f"site/{number}.page.get.py", 1, "warning", "complexity") for number in range(4)])
    assert [site.status(f"/{number}") for number in range(4)] == [200] * 4


def test_code_of_the_script_that_makes_the_app_is_held_to_the_same(site):
    site.write({"cylinder_main.py": app_script('def app_map(request):\n    total = 3\n    return HERE, "site"')})
    site.write(["site.page.get.py"])

    assert site.check(app=None) == (0, [("cylinder_main.py", 9, "warning", "unused")])
    assert site.served("cylinder_main.py", "/") == 200


PAGE = "site.page.get.py"
LABEL = "def label(name, count, *, mark='-'):\n    return f'{name}{mark}{count}'\n\n\n"
# the def of a call that never gets into it
UNCALLED = LABEL.replace(":\n", ":  # pragma: no cover\n", 1)
IS_ADMIN = "def is_admin(request):  # pragma: no cover\n    return 'admin' in request.args\n\n\n"
RUN = "def run(command, shell):\n    return str(command and shell)\n\n\n"

# (file, source, line, level, code, {url: the status that a server answers with}): each line is a mistake
MISTAKES = [
    # what the request, the response, abort() and a def of the file cannot take
    (PAGE, "def main(request):\n    return request.args('q')\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(request):\n    return request.get_json['a']\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(request):\n    return request.get_data.decode()\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(response):\n    response.freeze\n    return response\n", 2, "warning", "misuse", {"/": 200}),
    (PAGE, "def main(response):\n    response.json = {'a': 1}\n    return response\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(response):\n    response.status_code = 404,\n    return response\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(response):\n    response.delete_cookie('a', age=5)\n    return response\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(abort):\n    abort(401, 'Sign in', 'Basic')\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, f"{UNCALLED}def main():\n    return label('a')\n", 6, "error", "misuse", {"/": 500}),
    (PAGE, f"{UNCALLED}def main():\n    return label('a', 1, '+')\n", 6, "error", "misuse", {"/": 500}),
    (PAGE, f"{UNCALLED}def main():\n    return label('a', total=1)\n", 6, "error", "misuse", {"/": 500}),
    # a str beside a number
    (PAGE, "def main():\n    return 'Total: ' + len([1])\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(request):\n    return request.path + ': ' + 5\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main(request):\n    return str(request.args.get('n', 1) + 1)\n", 2, "warning", "misuse", {"/": 200, "/?n=2": 500}),
    (PAGE, "def main(request):\n    return str(request.args['n'] > 5)\n", 2, "error", "misuse", {"/?n=2": 500}),
    (PAGE, "import secrets\n\n\ndef main():\n    return secrets.token_hex(length=8)\n", 5, "error", "misuse", {"/": 500}),
    (PAGE, "from cylinder import get_app\n\n\ndef main():\n    return str(get_app(map='site'))\n", 5, "error", "misuse", {"/": 500}),
    (PAGE, "def main(request):\n    names = request.args.getlist('n')\n    names = names.sort()\n    return ', '.join(names)\n", 3, "warning", "misuse", {"/": 500}),
    # a function that is not called, which is always true
    (PAGE, f"{IS_ADMIN}def main(request, abort):\n    if is_admin:  # pragma: no branch\n        return 'secret'\n    abort(403)  # pragma: no cover\n", 6, "warning", "misuse", {"/": 200}),
    (PAGE, f"{IS_ADMIN}def main(request, abort):\n    if request.args or not is_admin:  # pragma: no cover\n        abort(403)\n    return 'secret'\n", 6, "warning", "misuse", {"/": 200}),
    (PAGE, "def main(request):\n    if request.get_json:  # pragma: no branch\n        return 'json'\n    return 'none'  # pragma: no cover\n", 2, "warning", "misuse", {"/": 200}),
    # a text and the values that it is given
    (PAGE, "def main():\n    return '{} {}'.format('a')\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main():\n    return '{name}'.format(title='a')\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main():\n    return '{'.format('a')\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main():\n    return '%s %s' % ('a',)\n", 2, "error", "misuse", {"/": 500}),
    (PAGE, "def main():\n    return '%s' % ('a', 'b')\n", 2, "error", "misuse", {"/": 500}),
    # what a module of Python or cylinder does not have
    (PAGE, "from cylinder import render_template\n\n\ndef main():\n    return render_template('a')\n", 1, "error", "attribute", {"/": 500}),
    (PAGE, "import cylinder\n\n\ndef main():\n    return cylinder.render_template('a')\n", 5, "error", "attribute", {"/": 500}),
    (PAGE, "import json\n\n\ndef main():\n    return json.parse('{}')\n", 5, "error", "attribute", {"/": 500}),
    (PAGE, "import datetime as dt\n\n\ndef main():\n    return str(dt.datetime.today_utc())\n", 5, "error", "attribute", {"/": 500}),
    (PAGE, "import os\n\n\ndef main():\n    return str(os.path.exist('x'))\n", 5, "error", "attribute", {"/": 500}),
    (PAGE, "import urllib.parse\n\n\ndef main():\n    return urllib.parse.encode('x')\n", 5, "error", "attribute", {"/": 500}),
    (PAGE, "from datetime import now\n\n\ndef main():  # pragma: no cover\n    return str(now())\n", 1, "error", "attribute", {"/": 500}),
    # a method that has the name of a function of Python, and an except that is there for something else
    (PAGE, "def rows(session):  # pragma: no cover\n    return session.exec('select 1')\n\n\ndef main():\n    return nothing\n", 6, "error", "undefined", {"/": 500}),
    (PAGE, "try:\n    shown = profile\nexcept Exception:\n    shown = 'x'\n\n\ndef main():\n    return shown\n", 2, "warning", "undefined", {"/": 200}),
    # an except that takes the error, and an annotation, which may never be run: the first line that is sure is the one given
    (PAGE, "def main():\n    try:\n        return 'Total: ' + 5\n    except TypeError:\n        return 'x'\n", 3, "warning", "misuse", {"/": 200}),
    (PAGE, "def main():\n    try:\n        return '{name}'.format(title='a')\n    except KeyError:\n        return 'x'\n", 3, "warning", "misuse", {"/": 200}),
    (PAGE, "import json\n\n\ndef main():\n    try:\n        return json.parse('1')\n    except ValueError:\n        return 'x'\n", 6, "error", "attribute", {"/": 500}),
    (PAGE, "from __future__ import annotations\n\n\ndef main(request: Request) -> str:\n    return 'x'\n", 4, "warning", "undefined", {"/": 200}),
    (PAGE, "from __future__ import annotations\n\n\ndef main(request: Request):\n    return Request\n", 5, "error", "undefined", {"/": 500}),
    # a part that another version of Python runs, or that is run where a name is missing
    (PAGE, "import sys\n\n\ndef main():\n    if sys.version_info < (3, 0):  # pragma: no cover\n        return unicode('x')\n    return 'x'\n", 6, "warning", "undefined", {"/": 200}),
    (PAGE, "import sys\n\n\ndef main():\n    if sys.version_info >= (3, 0):  # pragma: no branch\n        return 'x'\n    else:  # pragma: no cover\n        return 'x' + 5\n", 8, "warning", "misuse", {"/": 200}),
    (PAGE, "import json\n\n\ndef main():\n    if hasattr(json, 'loads'):  # pragma: no branch\n        return 'x'\n    else:  # pragma: no cover\n        return json.parse('1')\n", 8, "warning", "attribute", {"/": 200}),
    # a body that is no text gets as far as the server
    (PAGE, "def main(response):\n    response.data = {'a': 1}\n    return response\n", 2, "warning", "misuse", {"/": 200}),
    # a file that never gets to its main()
    (PAGE, "raise RuntimeError('closed')\n\n\ndef main():  # pragma: no cover\n    return 'x'\n", 4, "warning", "unreachable", {"/": 500}),
    # a finally that has the last word
    (PAGE, "def main(abort):\n    try:\n        abort(404)\n    finally:\n        return 'found'\n", 5, "warning", "abort-caught", {"/": 200}),
    (PAGE, "def main(abort):\n    try:\n        abort(404)\n    finally:\n        try:\n            print('x')\n        finally:\n            return 'found'\n", 8, "warning", "abort-caught", {"/": 200}),
    # another server that may never answer
    (PAGE, "from urllib.request import urlopen\n\n\ndef main():\n    with urlopen('data:,x') as answer:\n        return answer.read()\n", 5, "warning", "timeout", {"/": 200}),
    (PAGE, "import requests\n\n\ndef main():  # pragma: no cover\n    return requests.get('data:,x').text\n", 5, "warning", "timeout", {"/": 500}),
    # a number that the client may not have sent
    ("site/{n}.page.get.py", "def main(n):\n    return str(int(n))\n", 2, "warning", "number", {"/5": 200, "/abc": 500}),
    ("site/{n}.page.get.py", "def main(n):\n    n = float(n)\n    return str(n)\n", 2, "warning", "number", {"/5": 200, "/abc": 500}),
    (PAGE, "def main(request):\n    return str(int(request.args.get('n', 1)))\n", 2, "warning", "number", {"/": 200, "/?n=abc": 500}),
    (PAGE, "def main(request):\n    n = request.args.get('n') or 1\n    return str(int(n))\n", 3, "warning", "number", {"/": 200, "/?n=abc": 500}),
    # what the client sends, in a statement, a command and a path
    (PAGE, "def main(request, db):\n    return db.execute(f\"select '{request.args['q']}' from a\")\n", 2, "warning", "injection", {"/?q=1": 200}),
    (PAGE, "def main(request, db):\n    q = request.args['q']\n    return db.execute(\"select '%s' from a\" % (q,))\n", 3, "warning", "injection", {"/?q=1": 200}),
    (PAGE, "def main(request, db):\n    return db.execute('delete from a where b = {}'.format(request.args['q']))\n", 2, "warning", "injection", {"/?q=1": 200}),
    ("site/{n}.page.get.py", "def main(n, db):\n    return db.execute('update a set b = ' + n)\n", 2, "warning", "injection", {"/5": 200}),
    (PAGE, "def main(request, db):\n    q = request.args['q']\n    sql = 'select ' + q + ' from a'\n    return db.execute(sql)\n", 3, "warning", "injection", {"/?q=1": 200}),
    (PAGE, "def main(request, db):\n    names = request.args['q'].split(',')\n    return db.execute(f\"\"\"\n        SELECT {', '.join(names)} FROM a\"\"\")\n", 3, "warning", "injection", {"/?q=1": 200}),
    (PAGE, f"{RUN}def main(request):\n    return run('echo ' + request.args['q'], shell=True)\n", 6, "warning", "injection", {"/?q=1": 200}),
    ("site/{n}.page.get.py", f"{RUN}def main(n):\n    command = ' '.join(['echo', n])\n    return run(command, shell=True)\n", 7, "warning", "injection", {"/5": 200}),
    ("site/a.page.get.py", "def main(request):\n    name = 'site/' + request.args['f']\n    with open(name) as file:\n        return file.name\n", 3, "warning", "injection", {"/a?f=../site/a.page.get.py": 200}),
    (PAGE, "def main(request):\n    file = request.files.get('f') or request.args\n    file.save('files/' + file.filename)\n", 3, "warning", "injection", {"/": 500}),
    ("site/a.page.get.py", "def main(request):\n    with open('site/' + request.args['f']) as file:\n        return file.name\n", 2, "warning", "injection", {"/a?f=../site/a.page.get.py": 200}),
    ("site/a.page.get.py", "def main(request, abort):\n    name = 'site/' + request.args['f']\n    if not name:  # pragma: no cover\n        abort(404)\n    with open(name) as file:\n        return file.name\n", 5, "warning", "injection", {"/a?f=../site/a.page.get.py": 200}),
    (PAGE, "def main(request):\n    return str(eval(request.args['q']))\n", 2, "warning", "injection", {"/?q=len('ab')": 200}),
    (PAGE, "def main(request):\n    q = request.args['q']\n    exec(q)\n    return 'x'\n", 3, "warning", "injection", {"/?q=len('ab')": 200}),
    # what does nothing
    (PAGE, "def main(response):\n    response.status_code == 404\n    return response\n", 2, "warning", "no-effect", {"/": 200}),
    (PAGE, "def main(response):\n    ValueError('x')\n    return response\n", 2, "warning", "no-effect", {"/": 200}),
    (PAGE, f"from werkzeug import exceptions\n\n\ndef main(response):\n    exceptions.NotFound()\n    return response\n", 5, "warning", "no-effect", {"/": 200}),
    (PAGE, f"def main():  # pragma: no cover\n    return 'first'\n\n\n{RETURNS}", 1, "warning", "no-effect", {"/": 200}),
    # a test that can only go one way
    (PAGE, "def main(request):\n    n = request.args.get('n')\n    if n == '1':  # pragma: no cover\n        return 'a'\n"
     "    elif n == '2':  # pragma: no cover\n        return 'b'\n    elif n == '1':  # pragma: no cover\n        return 'c'\n    return 'd'\n", 7, "warning", "condition", {"/": 200}),
    (PAGE, "def main(request, abort):\n    n = request.args.get('n', 'a')\n    if n != 'a' or n != 'b':  # pragma: no branch\n        abort(400)\n    return n  # pragma: no cover\n", 3, "warning", "condition", {"/": 400, "/?n=b": 400}),
    (PAGE, "def main(request):\n    n = request.args.get('n')\n    return str(n == 'a' and n == 'b')\n", 3, "warning", "condition", {"/": 200}),
    (PAGE, "def main():\n    return {'a': 'one', 'b': 'two', 'a': 'three'}['a']\n", 2, "warning", "condition", {"/": 200}),
    (PAGE, "def main(request, abort):\n    if request.args.get('n') is not 'a-b':  # pragma: no branch\n        abort(404)\n    return 'a'  # pragma: no cover\n", 2, "warning", "condition", {"/?n=a-b": 404}),
    # a method that the file does not serve
    (PAGE, "def main(request):\n    if request.method == 'POST':  # pragma: no cover\n        return 'saved'\n    return 'form'\n", 2, "warning", "method", {"/": 200}),
    ("site/a.tree.post.py", "def main(request, remainder):\n    if request.method in ('GET', 'HEAD') and remainder:  # pragma: no cover\n        return 'a'\n    return 'b'\n", 2, "warning", "method", {"/a": 405}),
    # the remainder is a list
    ("site/a.tree.get.py", "def main(remainder):\n    return remainder.split('/')[0]\n", 2, "error", "remainder", {"/a/b": 500}),
    ("site/a.tree.get.py", "def main(remainder):\n    return str(remainder == 'b')\n", 2, "warning", "remainder", {"/a/b": 200}),
    ("site/a.tree.get.py", "def main(remainder):\n    return f'files/{remainder}'\n", 2, "warning", "remainder", {"/a/b": 200}),
    # what is imported and not used, and what is added to with nothing to add to
    (PAGE, f"import json\n\n\n{RETURNS}", 1, "warning", "unused", {"/": 200}),
    (PAGE, f"from os import path, sep\n\n\ndef main():\n    return sep\n", 1, "warning", "unused", {"/": 200}),
    (PAGE, "count = 0\n\n\ndef main():\n    count += 1\n    return str(count)\n", 5, "error", "undefined", {"/": 500}),
]


class _Database:
    def execute(self, statement, values=()):
        return f"{statement}{values}"

    def save(self, value):
        return str(value)


@pytest.mark.parametrize(("file", "source", "line", "level", "code", "answers"), MISTAKES)
def test_mistake_is_one_finding_at_its_line_and_an_error_only_where_it_is_always_a_500(
    site, file, source, line, level, code, answers
):
    site.write({file: _fails_at(source, line) if 500 in answers.values() and 200 not in answers.values() else source})

    assert level == "warning" or set(answers.values()) == {500}
    assert site.check() == (int(level == "error"), [(file, line, level, code)])
    with warnings.catch_warnings():
        # python has a warning of its own for some of these
        warnings.simplefilter("ignore", SyntaxWarning)
        assert {url: site.status(url, extras={"db": _Database()}) for url in answers} == answers


# (file, source, url): each is close to a mistake, and is none
MEANT = [
    (PAGE, f"{LABEL}def main():\n    both = ['a', 1]\n    return label(*both) + label(**{{'name': 'b', 'count': 2}}) + label('c', count=3, mark='+')\n", "/"),
    (PAGE, "def label(name, /, *more, **rest):\n    return name\n\n\ndef main():\n    return label('a', 1, 2, mark=3)\n", "/"),
    (PAGE, "def label():  # pragma: no cover\n    return 'a'\n\n\ndef main():\n    label = str\n    return label(5)\n", "/"),
    (PAGE, "def round(number):\n    return str(number)\n\n\ndef main():\n    return 'about ' + round(5)\n", "/"),
    (PAGE, "import functools\n\n\n@functools.partial\ndef label(name='a'):\n    return name\n\n\ndef main():\n    return label()\n", "/"),
    (PAGE, "def main(request, response):\n    response.call_on_close(response.close)\n    response.data = request.__class__.__name__\n    return response\n", "/"),
    (PAGE, "def main(response, abort):\n    if not response:  # pragma: no cover\n        abort(405, 'no', valid_methods=['GET'])\n    response.data = 'a' + str(1) + 'b' * len('cd')\n    return response\n", "/"),
    (PAGE, "def main(request):\n    n = request.args.get('n', 1, int)\n    return str(n + 1 + len(request.args) + request.args.get('m', 1, type=int))\n", "/?n=5"),
    (PAGE, "def main(request, abort):\n    try:\n        return str(int(request.args['n']))\n    except ValueError:  # pragma: no cover\n        abort(400)\n", "/?n=5"),
    (PAGE, "def main(request):\n    try:\n        return str(int(request.args['n']))\n    except:  # pragma: no cover\n        return 'none'\n", "/?n=5"),
    ("site/{n}.page.get.py", "def main(n, abort):\n    if not n.isdecimal():  # pragma: no cover\n        abort(404)\n    return str(int(n) + int('5') + int())\n", "/5"),
    (PAGE, "def main(request, db):\n    return db.execute('select ?', (request.args['q'],)) + db.execute('select a from b limit ' + str(len(request.args)))\n", "/?q=1"),
    (PAGE, "def main(request, db):\n    query = request.args['q']\n    return db.execute(query) + db.execute(f'Select one from {query}') + f'delete {query}'\n", "/?q=1"),
    (PAGE, "def main(request, db):\n    n, m = request.args.get('n', 1, int), 2\n    first = request.args.get('m', type=int)\n    return db.execute(f'select {n} from a limit {m}, {first}') + str(float(first or 1))\n", "/?n=5"),
    (PAGE, "def main(request, abort, db):\n    order = request.args.get('order', 'name')\n    if order not in ('name', 'age'):  # pragma: no cover\n        abort(400)\n    return db.execute(f'select a from b order by {order}')\n", "/"),
    (PAGE, "def main(request, abort, db):\n    if request.args['by'] not in ('name', 'age'):  # pragma: no cover\n        abort(400)\n    return db.execute(f\"select a from b order by {request.args['by']}\")\n", "/?by=age"),
    (PAGE, "import pathlib\n\nHERE = pathlib.Path(__file__).resolve().parent\n\n\ndef main(request, abort):\n    path = (HERE / request.args['f']).resolve()\n    if HERE not in path.parents:  # pragma: no cover\n        abort(404)\n    with open(path) as file:\n        return file.name\n", "/?f=site.page.get.py"),
    (PAGE, "import os\n\nHERE = os.path.realpath(os.path.dirname(__file__))\n\n\ndef main(request, abort):\n    path = os.path.join(HERE, request.args['f'])\n    if os.path.commonpath([HERE, os.path.realpath(path)]) != HERE:  # pragma: no cover\n        abort(404)\n    with open(path) as file:\n        return file.name\n", "/?f=site.page.get.py"),
    (PAGE, "import os\n\nHERE = os.path.realpath(os.path.dirname(__file__))\n\n\ndef main(request, abort):\n    path = os.path.join(HERE, request.args['f'])\n    if not os.path.realpath(path).startswith(HERE + os.sep):  # pragma: no cover\n        abort(404)\n    with open(path) as file:\n        return file.name\n", "/?f=site.page.get.py"),
    # what of a request is a number, or has one
    (PAGE, "def main(request):\n    since = request.if_modified_since\n    size = int(request.content_length or 0) + int(request.environ['SERVER_PORT'])\n    return str(size + float(request.accept_languages.quality('en')) + int(since.timestamp() if since else 0))\n", "/"),
    (PAGE, "from contextlib import suppress\n\n\ndef main(request):\n    with suppress(ValueError):\n        return str(int(request.args['n']))\n    return 'none'\n", "/?n=a"),
    (PAGE, "def main(request, db):\n    return db.save(request.args)\n", "/"),
    (PAGE, "from werkzeug.utils import secure_filename\n\n\ndef main(request):\n    name = request.args['f']\n    name = secure_filename(name)\n    with open(name) as file:\n        return file.name\n", "/?f=site.page.get.py"),
    ("site/{n}.page.get.py", "def main(n):\n    with open('site/{n}.page.' + n + '.py') as file:\n        return file.name\n", "/get"),
    (PAGE, f"{RUN}def main(request):\n    return run(['echo', request.args['q']], shell=False) + run('ls', shell=True)\n", "/?q=1"),
    (PAGE, "def main(response):\n    error = ValueError('x')\n    response.data = str(error)\n    print('x') == None or response\n    return response\n", "/"),
    (PAGE, "if __file__:\n\n    def label():\n        return 'a'\nelse:  # pragma: no cover\n\n    def label():\n        return 'b'\n\n\ndef main():\n    return label()\n", "/"),
    (PAGE, "def main(request):\n    a, b = request.args.get('a'), request.args.get('b')\n    return str(a == '1' or a == '2' or a != '1' or b != '2' != a)\n", "/"),
    (PAGE, "def main(request):\n    if request.method == 'HEAD' or request.method == 'GET':  # pragma: no branch\n        return 'a'\n    return 'b'  # pragma: no cover\n", "/"),
    ("site/a.page.default.py", "def main(request):\n    if request.method == 'POST':  # pragma: no cover\n        return 'saved'\n    return 'form'\n", "/a"),
    ("site/a.tree.get.py", "def main(remainder):\n    print(f'{remainder!r}', remainder == ['b'], remainder.count('b'))\n    remainder = '/'.join(remainder)\n    return remainder.upper() + f'{remainder}'\n", "/a/b"),
    (PAGE, "from __future__ import annotations\n\nimport json as _json\nfrom typing import Any\n\nif Any:  # pragma: no branch\n    import csv\n\n\ndef main(request: 'Any'):\n    return 'x'\n", "/"),
    (PAGE, "from datetime import date\n\n\ndef main(request):\n    first = '{0.path} {{}} {1!r:>5} {2[0]:%Y} {3:{4}}'.format(request, 2, [date(2026, 1, 1)], 1, 5)\n    return first + '{}{}'.format(*'ab') + '{a}'.format(**{'a': 1})\n", "/"),
    (PAGE, "def main(request):\n    return '%s%s' % (*'ab',) + '%s' % request.path + '%5.1f%%%*d%c' % (1, 3, 5, 65) + '%(a)s' % {'a': 1}\n", "/"),
    (PAGE, "import datetime\nimport json as codec\nimport os\nfrom datetime import datetime as moment\nfrom html import parser\n\n\ndef main():\n    now = datetime.datetime.now(datetime.timezone.utc), moment.fromisoformat('2026-01-01')\n    return codec.dumps([os.getpid(), os.path.join('a', *'bc'), str(now), parser.__name__], indent=2, default=str)\n", "/"),
    (PAGE, "import json\nimport urllib.parse\nimport urllib.request\nfrom types import SimpleNamespace\n\n\ndef parse(json):\n    return json.parse\n\n\ndef main():\n    return parse(SimpleNamespace(parse=urllib.parse.quote(json.dumps(urllib.request.__name__))))\n", "/"),
    (PAGE, "import logging\n\nlogging.TRACE = 5\n\n\ndef main():\n    return str(logging.TRACE)\n", "/"),
    (PAGE, "import sys\n\nif sys.version_info >= (3, 99):  # pragma: no cover\n    from itertools import later\nelse:\n    later = None\n\n\ndef main():\n    return str(later)\n", "/"),
    (PAGE, "from typing import TYPE_CHECKING\n\nif TYPE_CHECKING:  # pragma: no cover\n    from hashlib import _Hash\n\n\ndef main():\n    done: '_Hash | None' = None\n    return str(done)\n", "/"),
    (PAGE, "from decimal import Decimal\n\n\ndef total(prices: 'list[Decimal] | None' = None):\n    return str(prices)\n\n\ndef main():\n    return total()\n", "/"),
    (PAGE, "from fractions import Fraction\n\n\ndef total() -> 'Fraction | None':\n    return None\n\n\ndef main():\n    return str(total())\n", "/"),
    (PAGE, "import json\n\ntry:\n    from datetime import later\nexcept ImportError:\n    later = None\n\n\ndef main():\n    return json.parse('1') if hasattr(json, 'parse') else str(later)\n", "/"),
    (PAGE, f"{LABEL}def main(request):\n    make = request.args.get('make') or label\n    return make('a', 1) if make else 'x'\n", "/"),
    (PAGE, "import ast\n\n\ndef main(request):\n    q = request.args['q']\n    return str(ast.literal_eval(q) + eval('1') + (q is None) + (q is not True))\n", "/?q=1"),
    (PAGE, "from urllib.request import urlopen\n\nrequests = ('a',)\n\n\ndef main():\n    with urlopen('data:,x', timeout=5) as one, urlopen('data:,x', None, 5) as two:\n        return one.read() + two.read() + bytes(requests.count('a'))\n", "/"),
    (PAGE, "def main(request, response):\n    names = request.args.getlist('n')\n    try:\n        names.sort()\n        names = sorted(names)\n    finally:\n        response.call_on_close(lambda: names)\n\n        def done():  # pragma: no cover\n            return names\n\n        response.call_on_close(done)\n    return response\n", "/"),
    (PAGE, "from types import SimpleNamespace\n\n\ndef main():\n    table = SimpleNamespace(sort=lambda by: [by])\n    rows = table.sort(by='name')\n    return rows[0]\n", "/"),
    (PAGE, "def main():\n    count = 0\n\n    def add():\n        nonlocal count\n        count += 1\n\n    add()\n    return str(count)\n", "/"),
]


@pytest.mark.parametrize(("file", "source", "url"), MEANT)
def test_code_that_is_close_to_a_mistake_is_no_warning(site, file, source, url):
    site.write({file: source})

    assert site.check() == (0, [])
    assert site.status(url, extras={"db": _Database()}) == 200


@pytest.mark.parametrize(
    ("options", "findings", "status"),
    [
        ("", [("site.page.get.py", 2, "error", "misuse")], 500),
        # what the script does not write out may have the status
        (", abort_extra=dict([(404, Missing)])", [], 404),
    ],
)
def test_keyword_of_abort_is_held_against_the_class_that_the_status_has(site, options, findings, status):
    missing = (
        "from werkzeug.exceptions import NotFound\n\n\nclass Missing(NotFound):\n"
        "    def __init__(self, description=None, message=None):  # pragma: no cover\n"
        "        super().__init__(message)\n\n\nprint(Missing)\n\n\n"
    )
    site.write({"cylinder_main.py": app_script(missing + SITE_MAP, options)})
    site.write({"site.page.get.py": "def main(abort):\n    abort(404, message='no such order')\n"})

    assert site.check(app=None) == (len(findings), findings)
    assert site.served("cylinder_main.py", "/") == status


def test_name_that_only_code_which_is_closed_for_now_uses_is_no_warning(site):
    closed = "import json\n\n\ndef main(abort):\n    total = 3\n    abort(503)\n    return json.dumps(total)  # pragma: no cover\n"
    site.write({"site.page.get.py": closed})

    assert site.check() == (0, [("site.page.get.py", 7, "warning", "unreachable")])
    assert site.status("/") == 503


@pytest.mark.parametrize(
    ("hook", "source", "findings", "statuses"),
    [
        ("site/{n}.hook.early.py", "def main(response, n, abort):\n    if not n.isdigit():\n        abort(404)\n    return response\n", [], [200, 404, 200]),
        ("site.hook.early.py", "def main(request, response, abort):\n    if 'x' in request.args:\n        abort(404)\n    return response\n", ["site/{n}.page.get.py"], [200, 500, 404]),
        # a hook that takes it for a number is as wrong as the page
        ("site/{n}.hook.early.py", "def main(response, n, abort):\n    if int(n) > 100:\n        abort(404)\n    return response\n", ["site/{n}.hook.early.py"], [200, 500, 404]),
    ],
)  # fmt: skip
def test_placeholder_that_an_early_hook_asks_for_is_taken_to_be_checked_there(site, hook, source, findings, statuses):
    site.write({hook: source, "site/{n}.page.get.py": "def main(n):\n    return str(int(n))\n"})

    assert site.check() == (0, [(path, 2, "warning", "number") for path in findings])
    assert [site.status(url) for url in ("/5", "/abc", "/500?x=1")] == statuses


def test_name_that_python_does_not_have_is_said_of_the_python_that_runs_the_command(site):
    site.write({"site.page.get.py": _fails_at(_page("import json", "json.parse('1')"), 5)})

    _, printed = site.command("check", "site")

    assert f" json.parse, which Python {sys.version_info.major}.{sys.version_info.minor} does not have" in printed


@pytest.mark.parametrize("stop", ["breakpoint()", "pdb.set_trace()"])
def test_debugger_that_is_left_in_is_a_warning(site, monkeypatch, stop):
    site.write({"site.page.get.py": f"import pdb\n\n\ndef main():\n    {stop}\n    return pdb.__name__\n"})
    stopped = []
    monkeypatch.setattr(sys, "breakpointhook", lambda: stopped.append(stop))
    monkeypatch.setattr(pdb, "set_trace", lambda: stopped.append(stop))

    assert site.check() == (0, [("site.page.get.py", 5, "warning", "debugger")])
    assert (site.status("/"), stopped) == (200, [stop])


# Modules of an app's own, beside its script

STORE = "def orders():  # pragma: no cover\n    return 'tea'\n\n\ndef add(name, count):  # pragma: no cover\n    return name * count\n"
ADDS = "from {} import add\n\n\ndef page():\n    return add('tea')\n"


@pytest.fixture()
def importable(site, monkeypatch):
    """A webapp whose server can import the modules in the working directory, which are forgotten after the test."""
    monkeypatch.syspath_prepend(site.directory)
    before = set(sys.modules)
    yield site
    written = {path.stem for path in site.directory.iterdir()}
    for name in set(sys.modules) - before:
        if name.partition(".")[0] in written:
            del sys.modules[name]


def _page(imports, answer):
    return f"{imports}\n\n\ndef main():\n    return {answer}\n"


@pytest.mark.parametrize(
    ("files", "finding", "status"),
    [
        # what a handler asks of a module, held against the source of the module
        ({"store.py": STORE, PAGE: _page("import store", "store.all_orders()")}, (PAGE, 5, "attribute"), 500),
        ({"store.py": STORE, PAGE: _page("import store as shop", "shop.add('tea')")}, (PAGE, 5, "misuse"), 500),
        ({"store.py": STORE, PAGE: _page("from store import add", "add('tea', size=2)")}, (PAGE, 5, "misuse"), 500),
        ({"store.py": STORE, PAGE: "from store import all_orders\n\nmain = all_orders  # pragma: no cover\n"}, (PAGE, 1, "attribute"), 500),
        ({"store.py": STORE, PAGE: _page("from store import orders", "'open' if orders else 'closed'")}, (PAGE, 5, "misuse"), 200),
        ({"shop/__init__.py": "", PAGE: "import shop.store as store\n\nmain = store.main  # pragma: no cover\n"}, (PAGE, 1, "attribute"), 500),
        ({"shop/__init__.py": "", "shop/api/store.py": STORE, PAGE: _page("import shop.api.store", "shop.api.store.all_orders()")}, (PAGE, 5, "attribute"), 500),
        # a module that seems to make names, and does not
        ({"store.py": "def show(thing):  # pragma: no cover\n    return vars(thing)\n", PAGE: _page("import store", "store.RED")}, (PAGE, 5, "attribute"), 500),
        ({"store.py": "def fill(env):  # pragma: no cover\n    env.globals['a'] = env.modules\n", PAGE: _page("import store", "store.RED")}, (PAGE, 5, "attribute"), 500),
        # an except that is there for something else
        ({"shop/__init__.py": "", PAGE: "try:\n    from shop import local\nexcept KeyError:  # pragma: no cover\n    local = None\n\nmain = local  # pragma: no cover\n"}, (PAGE, 2, "attribute"), 500),
        # what is wrong in the module itself, and in one that it imports
        ({"store.py": "def page():\n    return json.dumps({})\n", PAGE: _page("import store", "store.page()")}, ("store.py", 2, "undefined"), 500),
        ({"store.py": "def page(:\n", PAGE: "import store\n\nmain = store.page  # pragma: no cover\n"}, ("store.py", 1, "syntax"), 500),
        ({"store.py": STORE, "web.py": ADDS.format("store"), PAGE: _page("import web", "web.page()")}, ("web.py", 5, "misuse"), 500),
        ({"shop/store.py": STORE, "shop/web.py": ADDS.format("shop.store"), PAGE: _page("from shop import web", "web.page()")}, ("shop/web.py", 5, "misuse"), 500),
        ({"shop/store.py": STORE, "shop/web.py": ADDS.format(".store"), PAGE: _page("import shop.web", "shop.web.page()")}, ("shop/web.py", 5, "misuse"), 500),
        ({"shop/__init__.py": ADDS.format(".store"), "shop/store.py": STORE, PAGE: _page("import shop", "shop.page()")}, ("shop/__init__.py", 5, "misuse"), 500),
        ({"shop/store.py": STORE, "shop/web/a.py": ADDS.format("..store"), PAGE: _page("import shop.web.a", "shop.web.a.page()")}, ("shop/web/a.py", 5, "misuse"), 500),
    ],
)  # fmt: skip
def test_mistake_in_a_module_or_in_the_use_of_one_is_an_error_where_it_is_a_500(importable, files, finding, status):
    importable.write(files)

    path, line, code = finding
    level = "error" if status == 500 else "warning"
    assert importable.check() == (int(status == 500), [(path, line, level, code)])
    assert importable.status("/") == status


@pytest.mark.parametrize(
    ("files", "answer"),
    [
        # names that a module has with no plain def or assignment of its own for them
        ({"store.py": "from textwrap import *\n"}, "store.dedent('x')"),
        ({"store.py": "def __getattr__(name):\n    return name\n"}, "store.anything"),
        ({"store.py": "def __getattr__(name):\n    return str.join\n"}, "store.anything('x', 'y')"),
        ({"store.py": "globals()['made'] = 'x'\n"}, "store.made"),
        ({"store.py": "vars()['made'] = 'x'\n"}, "store.made"),
        ({"store.py": "import sys\n\nsetattr(sys.modules[__name__], 'made', 'x')\n"}, "store.made"),
        ({"store.py": "import enum\n\n\n@enum.global_enum\nclass Kind(enum.IntEnum):\n    TEA = 1\n\n\nfirst = TEA\n"}, "str(store.TEA)"),
        ({"store.py": "import enum\nimport types\n\nenum.IntEnum._convert_('Kind', __name__, str.isupper, source=types.SimpleNamespace(TEA=1))\nfirst = TEA\n"}, "str(store.TEA)"),
        ({"store.py": "def start():\n    global made\n    made = 'x'\n    return made\n"}, "store.start() + store.made"),
        ({"store.py": "try:\n    import tomllib as reader\nexcept ImportError:  # pragma: no cover\n    reader = None\n"}, "store.reader.__name__"),
        ({"store.py": "try:\n    from store_kept import kept\nexcept Exception:\n    kept = 'x'\n", "store_kept.py": "names = 'x'\n"}, "store.kept"),
        ({"store.py": "try:\n    import package.kept as kept\nexcept ModuleNotFoundError:\n    kept = 'x'\n", "package/__init__.py": ""}, "store.kept"),
        ({"store.py": "x = 'x'\n"}, "store.__name__ + store.__file__ + str(store.__doc__)"),
        # a call of what a def alone does not tell
        ({"store.py": "import functools\n\n\n@functools.partial\ndef made(x):\n    return x\n"}, "store.made('x')"),
        ({"store.py": "class Made(str):\n    pass\n"}, "store.Made('x') + store.Made.__str__('x')"),
        ({"store.py": "def made():\n    return 'x'\n\n\nmade.calls = 'y'\n"}, "store.made() + store.made.calls"),
        # a class with the name of its module, which windows takes for the file of the module
        ({"store/__init__.py": "from .order import Order\n", "store/order.py": "class Order:\n    name = 'x'\n"}, "store.Order.name"),
        # a package, which has its modules and passes on what it imports
        ({"store/__init__.py": "from .names import first\n", "store/names.py": "first = 'x'\n"}, "store.first + store.names.first"),
        ({"store.py": "from . import names  # pragma: no cover\n", "store/__init__.py": "first = 'x'\n"}, "store.first"),
        ({"store/__init__.py": "from .names import first\n\nlabel = names.first + first\n", "store/names.py": "first = 'x'\n"}, "store.label"),
        ({"store/__init__.py": "from .api import names\n", "store/api/names.py": "first = 'x'\n"}, "store.api.names.first + store.names.first"),
        # what a module imports is there for others, or for what it does
        ({"store.py": "from store_names import first\n", "store_names.py": "first = 'x'\n"}, "store.first"),
        ({"store.py": "TABLES = ['x']\n\nimport store_tables\n", "store_tables.py": "import store\n\nstore.TABLES.append('y')\n"}, "store.TABLES[1]"),
    ],
)  # fmt: skip
def test_module_that_is_used_as_it_is_meant_is_no_warning(importable, files, answer):
    importable.write({**files, "site.page.get.py": _page("import store", answer)})

    assert importable.check() == (0, [])
    assert importable.status("/") == 200


def test_package_that_imports_a_name_for_others_is_no_warning(importable):
    importable.write({
        "shop/__init__.py": "from .store import orders\n",
        "shop/store.py": STORE,
        "site.page.get.py": "from shop import *\n\n\ndef main():\n    return orders()\n",
    })

    assert importable.check() == (0, [])
    assert importable.status("/") == 200


@pytest.mark.parametrize("imports", ["import tables", "import shop.tables", "from shop import tables"])
def test_module_of_the_app_that_is_imported_for_what_it_does_is_no_warning(importable, imports):
    importable.write({"tables.py": "", "shop/__init__.py": "", "shop/tables.py": ""})
    importable.write({"site.page.get.py": _page(imports, "'x'")})

    assert importable.check() == (0, [])
    assert importable.status("/") == 200


def test_abort_that_a_file_imports_is_not_held_against_the_one_of_cylinder(importable):
    importable.write({
        "problems.py": "from werkzeug.exceptions import NotFound\n\n\ndef abort(status, message):\n    raise NotFound(f'{status}{message}')\n",
        "site.page.get.py": "from problems import abort\n\n\ndef main():\n    abort(404, message='no such order')\n",
    })

    assert importable.check() == (0, [])
    assert importable.status("/") == 404


def test_name_that_the_script_sets_in_a_module_is_there_for_the_handlers(importable):
    script = app_script(SITE_MAP).replace("import cylinder\n", "import cylinder\nimport store\n\nstore.db = 'x'\n")
    importable.write({"store.py": "name = 'x'\n", "cylinder_main.py": script})
    importable.write({"site.page.get.py": _page("import store", "store.db.upper()")})

    assert importable.check(app=None) == (0, [])
    assert importable.served("cylinder_main.py", "/") == 200
    # with no script that sets it, it is not there
    assert importable.check() == (1, [("site.page.get.py", 5, "error", "attribute")])


@pytest.mark.parametrize("can_be_imported", [False, True])
def test_package_that_sets_its_own_path_is_never_run(site, monkeypatch, can_be_imported):
    if can_be_imported:
        monkeypatch.syspath_prepend(site.directory)
    site.write({
        "extended/__init__.py": "import pathlib\nfrom pkgutil import extend_path\n\n"
        "__path__ = extend_path(__path__, __name__)\npathlib.Path('ran').touch()\n",
        "site.page.get.py": _page("import extended", "extended.names"),
    })

    assert site.check() == (1, [("site.page.get.py", 5, "error", "attribute")])
    assert not (site.directory / "ran").exists()


def test_package_that_pip_put_beside_the_script_is_not_of_the_app(importable):
    unused = "def page():\n    total = 3\n    return 'x'\n"
    importable.write({
        "vendored/__init__.py": "",
        "vendored/names.py": unused,
        "vendored_too.py": unused,
        "vendored-1.0.dist-info/RECORD": "vendored/__init__.py,,\nvendored/names.py,sha256=x,41\nvendored_too.py,,\n",
        "site.page.get.py": _page("import vendored.names\nimport vendored_too", "vendored.names.page() + vendored_too.page()"),
    })

    status, printed = importable.command("check", "site")

    assert (status, printed.splitlines()[:2]) == (0, ["Read 1 handler file of site.", "Found nothing wrong."])
    assert importable.status("/") == 200


def test_python_that_is_built_without_one_of_its_modules_can_run_the_command(site, monkeypatch):
    # as import has it for a module that cannot be there
    monkeypatch.setitem(sys.modules, "sqlite3", None)
    site.write({"site.page.get.py": _fails_at(_page("import sqlite3", "sqlite3.sqlite_version"), 1)})

    assert site.check() == (0, [])
    assert site.status("/") == 500


def test_modules_are_read_beside_the_script_and_never_run(site):
    script = app_script(SITE_MAP).replace("import cylinder\n", "import cylinder\nimport jobs\n") + "jobs.start(1)\n"
    site.write({
        "app/cylinder_main.py": script,
        "app/jobs.py": "import pathlib\n\npathlib.Path('ran').touch()\n\n\ndef start():\n    breakpoint()\n",
        "app/site.page.get.py": "import cylinder_main\nimport installed\n\n\ndef main():\n    return installed.name + cylinder_main.HERE.name\n",
        # the command is run here, and the app is not
        "installed.py": "names = 'x'\n",
    })

    status, printed = site.command("check", "app/cylinder_main.py")

    assert (status, [match.group("path", "line", "code") for match in FINDING.finditer(printed)]) == (
        1,
        [("app/cylinder_main.py", "14", "misuse"), ("app/jobs.py", "7", "debugger")],
    )
    assert printed.startswith("Read 1 handler file of app/site, and 2 modules.\n")
    assert "jobs" not in sys.modules
    assert not (site.directory / "ran").exists()


def test_explain_says_what_a_handler_asks_of_a_module_and_nothing_of_the_module_itself(site):
    site.write({"store.py": "def page():\n    return missing\n", "site.page.get.py": _page("import store", "store.pages()")})

    _, printed = site.command("explain", "site", "GET", "/")

    assert [match["code"] for match in FINDING.finditer(printed)] == ["attribute"]


def test_version_is_the_one_of_the_framework(site):
    with pytest.raises(SystemExit) as stopped:
        cylinder_cli.main(["--version"])

    assert stopped.value.code == 0
    assert site.capsys.readouterr().out == f"cylinder {cylinder.__version__}\n"


def test_command_runs_as_a_module_too_and_not_the_modules_of_the_app(site, monkeypatch):
    site.write({"site/broken.page.get.py": "def main(response):\n    return missing\n", "argparse.py": "1 / 0\n"})
    monkeypatch.setattr(sys, "argv", ["cylinder_cli", "check", "site"])
    # as "python -m" starts: with the working directory first, and argparse not imported yet
    monkeypatch.setattr(sys, "path", [str(site.directory), *sys.path])
    monkeypatch.delitem(sys.modules, "argparse")

    with pytest.raises(SystemExit) as stopped:
        runpy.run_module("cylinder_cli", run_name="__main__")

    assert stopped.value.code == 1
    assert "[undefined]" in site.capsys.readouterr().out


def _shared(line, given="given", first="pass"):
    """Return a script that makes something at its top, on line 11, and gives it to every request as an extra.

    first is what app_map() does before that.
    """
    define = f'{line}\n\n\ndef app_map(request):\n    {first}\n    return HERE, "site", {{"given": {given}}}'
    return f"import sqlite3\nfrom types import SimpleNamespace\n\n{app_script(define)}"


def test_namespace_that_every_request_shares_is_a_warning(site):
    site.write({"cylinder_main.py": _shared("given = SimpleNamespace()\nprint(sqlite3)")})
    site.write({"site.page.get.py": "def main(request, given):\n    given.__dict__.update(request.args)\n    return str(given)\n"})

    assert site.check(app=None) == (0, [("cylinder_main.py", 11, "warning", "shared")])
    client = site.made_by("cylinder_main.py")
    assert client.get("/?user=alice").text == client.get("/").text == "namespace(user='alice')"


def test_namespace_that_app_map_sets_for_one_request_and_every_other_shares_is_a_warning(site):
    script = _shared("given = SimpleNamespace()\nprint(sqlite3)", first="given.host = request.host")
    site.write({"cylinder_main.py": script, "site.page.get.py": "def main(given):\n    return given.host\n"})

    assert site.check(app=None) == (0, [("cylinder_main.py", 11, "warning", "shared")])
    assert site.served("cylinder_main.py", "/") == 200


def test_sqlite_connection_that_every_thread_shares_is_a_warning(site):
    site.write({"cylinder_main.py": _shared('given = sqlite3.connect(":memory:")\nprint(SimpleNamespace)')})
    # python warns of a connection that is never closed
    page = "def main(request, given):\n    if request.args:\n        given.close()\n        return 'closed'\n    return str(given.execute('select 1').fetchall())\n"
    site.write({"site.page.get.py": page})

    assert site.check(app=None) == (0, [("cylinder_main.py", 11, "warning", "shared")])
    client = site.made_by("cylinder_main.py")
    with concurrent.futures.ThreadPoolExecutor() as pool:
        # it works in the thread that made it, as in a test, and in no thread of a server
        assert (client.get("/").status_code, pool.submit(client.get, "/").result().status_code) == (200, 500)
    assert client.get("/?close=1").text == "closed"


@pytest.mark.parametrize(
    ("line", "given", "first"),
    [
        ("given = SimpleNamespace(debug=True)", "given", "pass"),
        ("given = SimpleNamespace()", "vars(given)", "pass"),
        ("given = None", "SimpleNamespace()", "pass"),
        ('given = sqlite3.connect(":memory:", check_same_thread=False)', "given", "pass"),
        # the settings of the app, and a name that app_map() gives another thing
        ("given = SimpleNamespace()\ngiven.debug = True", "given", "pass"),
        ('given = sqlite3.connect(":memory:")', "given", 'given = sqlite3.connect(":memory:")'),
    ],
)
def test_what_is_made_for_each_request_or_meant_to_be_shared_is_no_warning(site, line, given, first):
    site.write({"cylinder_main.py": _shared(f"{line}\nprint(sqlite3, SimpleNamespace, given)", given, first)})
    site.write(["site.page.get.py"])

    assert site.check(app=None) == (0, [])


# An OpenAPI document beside the site

API = dict.fromkeys(
    [
        "site.page.get.py",
        "site/api.page.get.py",
        "site/api.hook.early.py",
        "site/api/users.page.get.py",
        "site/api/users.page.post.py",
        "site/api/users/{user_id}.page.get.py",
        "site/api/users/{user_id}.page.delete.py",
        "site/api/anything.page.default.py",
        "site/api/files/deep.txt",
        "site/about.page.get.py",
    ],
    RETURNS,
) | {"site/api/files.tree.get.py": TREE}
DOCUMENT = {
    "/api/users": {"get": {"responses": {"200": {}}}, "post": {}, "parameters": []},
    "/api/users/{user_id}": {"get": {}, "delete": {}},
}


def _document(site, paths, **more):
    """Write an OpenAPI document with these paths, and return the arguments that check the site against it."""
    (site.directory / "api.json").write_text(json.dumps({"openapi": "3.1.0", "paths": paths, **more}), encoding="utf-8")
    return "--openapi", "api.json"


def test_document_that_lists_what_the_pages_beneath_its_paths_serve_matches(site):
    site.write(API).write({"site/api/openapi.json.page.get.py": FILE_SERVER, "site/api/openapi.json": "{}"})

    assert site.check(*_document(site, DOCUMENT)) == (0, [])
    # what a .default page, a .tree. page and a HEAD of a GET page answer is served as well
    more = {"/api/anything": {"patch": {}}, "/api/files/a/b": {"get": {}}, "/api/users/7": {"head": {}}}
    assert site.check(*_document(site, DOCUMENT | more)) == (0, [])


def test_operation_that_no_page_serves_and_page_that_the_document_leaves_out_are_errors(site):
    site.write(API)
    paths = {"/api/users": {"get": {}, "put": {}}, "/api/users/{user_id}": {"get": {}}, "/api/teams/": {"get": {}}}

    status, printed = site.command("check", "site", *_document(site, paths))

    assert status == 1
    assert [line for line in printed.splitlines() if "error" in line] == [
        "api.json: error: lists GET /api/teams/, which no page serves: a request for it is a 404 [openapi]",
        "api.json: error: lists PUT /api/users, which no page serves: a request for it is a 405 [openapi]",
        "site/api/users.page.post.py: error: serves POST /api/users, which is not in api.json [openapi-unlisted]",
        "site/api/users/{user_id}.page.delete.py: error: serves DELETE /api/users/{user_id}, which is not in api.json "
        "[openapi-unlisted]",
        "Found 4 errors.",
    ]
    # each of the two has a code of its own, so that a webapp with pages that are meant to stay out of the
    # document can ignore the one and keep the other
    document = ("--openapi", "api.json")
    assert [code for _, _, _, code in site.check(*document, "--ignore", "openapi-unlisted")[1]] == ["openapi"] * 2
    assert [code for _, _, _, code in site.check(*document, "--ignore", "openapi")[1]] == ["openapi-unlisted"] * 2


def test_document_covers_the_directory_that_all_of_its_paths_are_in(site):
    site.write(API)
    unlisted = (0, "error", "openapi-unlisted")
    users = [("site/api/users.page.get.py", *unlisted), ("site/api/users.page.post.py", *unlisted)]
    user = [("site/api/users/{user_id}.page.delete.py", *unlisted), ("site/api/users/{user_id}.page.get.py", *unlisted)]

    # two paths that are in no directory together but /api
    paths = {"/api/users/{user_id}": {"get": {}, "delete": {}}, "/api/files/a/b": {"get": {}}}
    assert site.check(*_document(site, paths)) == (1, users)
    # one path, which is in /api
    assert site.check(*_document(site, {"/api/users": {"get": {}, "post": {}}})) == (1, user)
    # no path at all: the whole site, of which the page at its root is the one that is not beneath it
    others = [("site/about.page.get.py", *unlisted), ("site/api.page.get.py", *unlisted)]
    assert site.check(*_document(site, {})) == (1, [*others, *users, *user])


def test_paths_of_a_document_follow_the_path_of_its_first_server(site):
    site.write(API)
    paths = {path.removeprefix("/api"): item for path, item in DOCUMENT.items()}

    assert site.check(*_document(site, paths, servers=[{"url": "https://example.com/api/"}, {"url": "/v2"}])) == (0, [])
    assert site.check(*_document(site, paths, servers=[]))[0] == 1
    # relative to where the document is served, which is taken to be the root
    assert site.check(*_document(site, paths, servers=[{"url": "./api"}])) == (0, [])
    assert site.check(*_document(site, paths, servers=[{"url": "api"}])) == (0, [])


def test_variables_in_the_url_of_a_server_have_their_default_values(site):
    site.write(API)
    paths = {path.removeprefix("/api"): item for path, item in DOCUMENT.items()}
    variables = {"scheme": {"default": "https"}, "base": {"default": "api"}, "port": {"default": 8443}}
    server = {"url": "{scheme}://example.com:{port}/{base}", "variables": variables}

    assert site.check(*_document(site, paths, servers=[server])) == (0, [])


def test_page_for_a_method_that_a_document_has_no_key_for_is_not_missed_in_it(site):
    site.write(API).write(["site/api/users.page.purge.py"])

    assert site.check(*_document(site, DOCUMENT)) == (0, [])


def test_document_can_have_extensions_among_its_paths_and_a_byte_order_mark(site):
    site.write(API)
    document = {"openapi": "3.1.0", "paths": {"x-internal": True, **DOCUMENT}}
    (site.directory / "api.json").write_text(json.dumps(document), encoding="utf-8-sig")

    assert site.check("--openapi", "api.json") == (0, [])


def test_parameter_that_the_document_names_otherwise_is_a_warning(site):
    site.write(API)
    paths = {"/api/users": DOCUMENT["/api/users"], "/api/users/{id}": {"get": {}, "delete": {}}}

    status, printed = site.command("check", "site", *_document(site, paths))

    assert status == 0
    assert printed.splitlines()[1:3] == [
        "api.json: warning: DELETE /api/users/{id} names a parameter {id}, which the files name {user_id} "
        "[openapi-parameter]",
        "api.json: warning: GET /api/users/{id} names a parameter {id}, which the files name {user_id} [openapi-parameter]",
    ]


def test_status_that_a_page_or_a_hook_above_it_answers_with_is_a_warning_where_the_document_leaves_it_out(site):
    site.write(API).write({
        "site.hook.early.py": 'def main(response, abort):\n    abort(308, "/")\n',
        "site/api.hook.early.py": "def main(response, abort):\n    abort(401)\n",
        "site/api/users.page.post.py": "def main(request, response, abort):\n    if request.args:\n        abort(409)\n"
        "    if not request.is_json:\n        abort(303, '/')\n"
        "    response.status_code = 201\n    return response\n",
    })
    listed = {"201": {}, "303": {}, "401": {}, "409": {}}
    document = {
        "/api/users": {"get": {"responses": {"4XX": {}}}, "post": {"responses": {"201": {}}}},
        "/api/users/{user_id}": {"get": {"responses": {"default": {}}}, "delete": {"responses": {"204": {}}}},
    }

    status, printed = site.command("check", "site", *_document(site, document))

    assert status == 0
    assert printed.splitlines()[1:4] == [
        "api.json: warning: DELETE /api/users/{user_id} can answer with 401, which the document does not list for it "
        "[openapi-status]",
        "api.json: warning: POST /api/users can answer with 303, 401, 409, which the document does not list for it "
        "[openapi-status]",
        "Found 2 warnings.",
    ]
    document["/api/users"]["post"]["responses"] = listed
    document["/api/users/{user_id}"]["delete"]["responses"] = listed
    assert site.check(*_document(site, document)) == (0, [])


def test_status_of_a_hook_counts_only_for_the_methods_that_reach_it(site):
    site.write(API).write({
        "site/api.hook.early.py": 'METHODS = ("PATCH",)\n\n\ndef main(request, response, abort):\n'
        '    if request.method in ("POST", "PUT") and not request.is_json:\n        abort(415)\n'
        '    if request.method == "DELETE":\n        abort(403)\n'
        "    if request.method in METHODS:\n        abort(409)\n"
        "    if request.args:\n        abort(400)\n"
        '    if request.method not in ("GET", "HEAD"):\n        abort(405)\n    else:\n        abort(406)\n',
    })
    document = {"/api/users": {"get": {}, "post": {}}, "/api/users/{user_id}": {"get": {}, "delete": {}}}

    status, printed = site.command("check", "site", *_document(site, document))

    # a method that the code names is followed; anything else is taken to be possible
    assert [line.split(" can answer with ")[1] for line in printed.splitlines() if "can answer" in line] == [
        "400, 403, 405, 409, which the document does not list for it [openapi-status]",
        "400, 406, 409, which the document does not list for it [openapi-status]",
        "400, 406, 409, which the document does not list for it [openapi-status]",
        "400, 405, 409, 415, which the document does not list for it [openapi-status]",
    ]
    assert [line.split(": warning: ")[1].split(" can")[0] for line in printed.splitlines() if "can answer" in line] == [
        "DELETE /api/users/{user_id}",
        "GET /api/users",
        "GET /api/users/{user_id}",
        "POST /api/users",
    ]


def test_status_of_a_hook_counts_for_every_method_where_its_test_of_the_method_is_not_equality(site):
    site.write(API).write({
        "site/api.hook.early.py": 'def main(request, response, abort):\n    if request.method is "POST":\n'
        "        abort(415)\n    return response\n",
    })

    status, printed = site.command("check", "site", *_document(site, {"/api/users": {"get": {}, "post": {}}}))

    assert "GET /api/users can answer with 415" in printed
    assert "POST /api/users can answer with 415" in printed


def test_chat_example_and_its_document_have_nothing_wrong(site, monkeypatch):
    monkeypatch.chdir(REPO)

    # its extras and its webapp are read from the script, and its app_map() is in another function there
    status, printed = site.command("check", "examples/chat/cylinder_main.py", "--openapi", f"{CHAT}/api/openapi.json")

    assert (status, printed) == (0, f"Read 24 handler files of {CHAT}, and 1 module.\nFound nothing wrong.\n")


# What the package and the documentation say of the command


def test_package_has_the_command_and_the_modules_that_it_runs():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["scripts"] == {"cylinder": "cylinder_cli:main"}
    assert sorted(project["tool"]["setuptools"]["py-modules"]) == ["cylinder", "cylinder_cli", "cylinder_lint"]


def test_pre_commit_hook_runs_the_command_that_the_package_installs_and_the_documentation_shows_it():
    # read as text, since the jobs that test the oldest versions have no YAML parser
    hooks = (REPO / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
    scripts = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["scripts"]
    shown = (REPO / "docs-src" / "cli.md").read_text(encoding="utf-8")

    assert re.search(r"^- id: cylinder-check$", hooks, re.M)
    assert re.search(r"^  entry: (\S+) check$", hooks, re.M)[1] in scripts
    # installed by pre-commit from the repository, with no file names, which the command does not take
    assert re.search(r"^  language: python$", hooks, re.M) and re.search(r"^  pass_filenames: false$", hooks, re.M)
    # on every commit, since the check reads more than the Python files that change, and printing what it finds
    # where it passes, which pre-commit otherwise hides
    assert re.search(r"^  always_run: true$", hooks, re.M) and re.search(r"^  verbose: true$", hooks, re.M)
    # and only at a commit, a push, or a run by hand, since a hook that always runs would otherwise run at every
    # git hook that a project installs, by the names of these stages that pre-commit has had since 3.2.0
    assert re.search(r"^  stages: \[pre-commit, pre-push, manual\]$", hooks, re.M)
    assert re.search(r"^  minimum_pre_commit_version: 3\.2\.0$", hooks, re.M)
    assert "repo: https://github.com/plasmacan/cylinder" in shown and "id: cylinder-check" in shown
    # at the release that this version is
    assert f"rev: v{cylinder.__version__}\n" in shown


def test_every_code_of_a_finding_is_one_that_can_be_ignored_and_that_the_documentation_explains():
    source = "".join(path.read_text(encoding="utf-8") for path in (REPO / "src").glob("cylinder_*.py"))
    documentation = (REPO / "docs-src" / "cli.md").read_text(encoding="utf-8")

    assert set(re.findall(r'\b(?:error|warning|raises)\(\s*"([a-z-]+)"', source)) == set(cylinder_cli.CODES)
    # each code is explained once, in an entry of its own that starts with its name
    explained = re.findall(r"^-   \*\*`([a-z-]+)`\*\*", documentation, re.M)
    assert sorted(explained) == sorted(cylinder_cli.CODES)


def test_design_notes_name_everything_of_the_framework_that_the_command_uses():
    # none of it is promised, so whoever changes one of those names has to know that the command uses it
    tree = ast.parse((REPO / "src" / "cylinder_cli.py").read_text(encoding="utf-8"))
    used = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "cylinder"
    }
    notes = (REPO / "docs-src" / "design.md").read_text(encoding="utf-8")
    about_the_command = notes.split("\n## The cylinder command\n")[1].split("\n## ")[0]

    assert used.isdisjoint(cylinder.__all__)
    assert sorted(name for name in used if f"`{name}" not in about_the_command) == []

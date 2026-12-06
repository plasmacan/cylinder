"""The cylinder command: what it says of a request and of a webapp, held against what a server does with them."""

import ast
import importlib.util
import io
import json
import os
import pathlib
import re
import sys
import tomllib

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

    def served(self, script, url, method="GET", **kwargs):
        """Return the status that the app which a script makes answers a request with. The script is run.

        It is run as a module with a loader, as an imported script is: a traceback through one with none
        warns on python 3.15, and a warning fails a test.
        """
        spec = importlib.util.spec_from_file_location("script", self.directory / script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.app.test_client().open(url, method=method, **kwargs).status_code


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
    define = f'import os\n\nSHOP = "shop"\n\n\ndef app_map(request):\n    return {written}'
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
    define = f"import os\n\n\ndef app_map(request):\n    return {written}"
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
    "async def main(response):\n    async with lock:\n        pass\n": 3,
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
        "def main(response):\n    try:\n        number = int('1')\n    except ValueError:\n        return 'no'\n"
        "    else:\n        return response\n",
        "def main(response):\n    def helper():\n        return None\n    helper()\n    return response\n",
        "def main(response):\n    helper = lambda: None\n    return helper() or response\n",
        "async def main(response, pool):\n    await pool.close()\n",
        "def main(request, response, abort):\n    if not request.args:\n        abort(400)\n"
        "        return  # pragma: no cover\n    return response\n",
        "def main(response, abort):\n    try:\n        abort(404)\n        return None\n    finally:\n        pass\n",
    ],
)
def test_main_that_may_always_leave_some_other_way_is_not_said_to_return_none(site, source):
    site.write({"site.page.get.py": source})

    assert site.check() == (0, [])
    if "request.args" in source:
        assert (site.status("/"), site.status("/?x=1")) == (400, 200)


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
        [("site/pages/{page}.page.get.py", 2, "warning", "placeholder-str"), ("site/users/{user_id}.page.get.py", 2, "warning", "placeholder-str")],
    )
    assert [site.status(url) for url in ("/users/7", "/pages/1", "/items/1")] == [200, 500, 200]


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
        "site/api/users.page.post.py": "def main(response, abort):\n    abort(409)\n    abort(303, '/')\n"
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
        '    if request.method not in ("GET", "HEAD"):\n        abort(405)\n    else:\n        abort(406)\n'
        "    if request.method in METHODS:\n        abort(409)\n"
        "    if request.args:\n        abort(400)\n    return response\n",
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

    assert (status, printed) == (0, f"Read 24 handler files of {CHAT}.\nFound nothing wrong.\n")


# What the package and the documentation say of the command


def test_package_has_the_command_and_the_module_that_it_runs():
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["scripts"] == {"cylinder": "cylinder_cli:main"}
    assert sorted(project["tool"]["setuptools"]["py-modules"]) == ["cylinder", "cylinder_cli"]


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
    source = (REPO / "src" / "cylinder_cli.py").read_text(encoding="utf-8")
    documentation = (REPO / "docs-src" / "cli.md").read_text(encoding="utf-8")

    assert set(re.findall(r'\b(?:error|warning)\(\s*"([a-z-]+)"', source)) == set(cylinder_cli.CODES)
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

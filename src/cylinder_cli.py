"""
The cylinder command says what an app does with a request, and what is wrong in it, from its source alone.

It reads the script that makes the app, the listings of directories, and the source of handler files and of
the modules that they import. It runs nothing of the app: not the script, no module, no handler file, no
hook and no app_map(). So it writes nothing, and cannot change what an app has stored. The files that
answer a URL are found by the functions of cylinder.py that find them for a server, so what is said here of
a request is what a server does with it.

The documentation of the command: https://plasmacan.github.io/cylinder/cli/
"""

import sys

# "python -m" puts the working directory first, where a module of the app would be run in place of one of Python's
if __name__ == "__main__" and not sys.flags.safe_path:
    del sys.path[0]

import argparse
import ast
import contextlib
import inspect
import json
import os
import re
import urllib.parse
import warnings
from collections import Counter, namedtuple
from http import HTTPStatus
from types import SimpleNamespace

import werkzeug.exceptions

import cylinder
from cylinder_lint import (
    FUNCTIONS,
    TRIES,
    Modules,
    attribute_findings,
    client_findings,
    code_findings,
    error,
    from_request,
    has_own_abort,
    is_abort,
    mark_what_passes,
    matches_all,
    misfit,
    name_of,
    names_in,
    own_nodes,
    raises,
    remainder_findings,
    shared_findings,
    unused_import_findings,
    warning,
)

# The parameters that Cylinder passes itself: the names in params when run_files() of cylinder.py looks for
# the levels of a request. A test checks them against what a server says is available.
OWN_PARAMETERS = ("request", "response", "abort", "logger", "request_id", "e", "remainder")
# What of a request cannot be read while it is shallow, as it is in a hook and in an error handler: see
# process_module() of cylinder.py.
BODY_READERS = frozenset(("form", "data", "files", "json", "values", "stream", "get_data", "get_json"))
# the first parameters of werkzeug's set_cookie() in their order, and the ones that keep a cookie from a
# script, from plain HTTP and from a request that another site makes
COOKIE_PARAMETERS = "key value max_age expires path domain secure httponly samesite".split()
COOKIE_PROTECTIONS = ("httponly", "secure", "samesite")
# the keys of a path in an OpenAPI document that are operations
OPENAPI_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
# what Cylinder passes app_map(): the names in params when run_files() of cylinder.py calls it
APP_MAP_PARAMETERS = ("request", "response", "abort", "logger", "request_id")
# what of a request says which path it is for, as a .tree. handler reads it to tell the paths beneath apart
PATH_READERS = frozenset(("path", "full_path", "url", "base_url", "environ"))
# the methods that change a list, a dict or a set in place, and what makes one
CHANGERS = frozenset(
    ("append", "extend", "insert", "remove", "pop", "clear", "update", "setdefault", "add")
)
CONTAINERS = frozenset(("dict", "list", "set", "defaultdict", "OrderedDict", "Counter", "deque"))
# what makes a path, or gives back the path that it is given, in pathlib and os.path
PATH_MAKERS = frozenset(("Path", "PurePath", "join", "str", "fspath", "abspath", "realpath", "normpath"))
LOOPS = (ast.For, ast.AsyncFor, ast.While)
# Every code that a finding can have, which --ignore takes. The documentation says what each one means.
CODES = (
    "syntax main parameter return body redirect placeholder link app-map async abort-status error-status "
    "filename module shadowed remainder static static-root cookie answer state index inside placeholder-str "
    "location open-redirect tree cache exception undefined attribute misuse abort-caught number injection timeout debugger "
    "shared method no-effect condition unreachable unused complexity "
    "openapi openapi-unlisted openapi-parameter openapi-status"
).split()

# what a handler file names main, where it is not a def that can be read: cylinder's file server, or
# something that only running the file would tell
STATIC, UNKNOWN = "static", "unknown"
# a file that is named as a hook is, with another word where "early" or "late" goes
misnamed_hook = re.compile(r"\.hook\.[^.]+\.py$")
# a URL as it is given to the command: its path is what follows the host, up to the query
url_parts = re.compile(r"(?:[A-Za-z][A-Za-z0-9+.-]*://[^/?#]*)?([^?#]*)", re.DOTALL)
# a Cache-Control that lets a response be stored and used again
reusable = re.compile(r"public|immutable|max-age=[1-9]", re.IGNORECASE)
# the script that makes the app where none is given, by the name that the documentation gives it
DEFAULT_APP = "cylinder_main.py"
# what to do where the script that makes the app does not say which webapp it serves
INSTEAD = "give the path of the webapp, and name its extras with --extras"
# a location that is a path of the site the request was for, and not of another host
local_path = re.compile(r"/(?![/\\])")

# the webapp that the command is asked about: its directory and name as app_map() returns them, and the
# directory as it was given, which the paths that are printed start with
Site = namedtuple("Site", "directory name given")
# What a URL segment is named for in a directory: see find_levels() of cylinder.py. segments is the names
# that lead to it from the site, and files is [(filename, role)] for the handler files named for it.
Level = namedtuple("Level", "directory name listing segments files")
# What a check is told of the site: the names of the extras and the statuses that the abort_extra of
# get_app() gives a class, each None where they are not known, the names of every placeholder in it, and as
# checked the names that its early hooks ask for, which are taken to be checked there. A check adds to the last
# three: assumed counts the files that ask for a name which can only be an extra, refused holds what
# find_levels() has said of a placeholder so far, and modules is the Modules of the app.
Scope = namedtuple("Scope", "site extras abort_extra placeholders checked assumed refused modules")
# a handler file as it is read: its syntax tree and what it names main, or why it does not compile
Source = namedtuple("Source", "tree main error")
# what a server runs for a request: see route_of()
Route = namedtuple("Route", "levels params refusal early page late handlers status allow is_canonical")


class UsageError(Exception):
    """What the command was given cannot be used, such as a path that is no webapp."""


class TurnedDown(Exception):
    """Raised in place of an HTTP error by the abort() that turn_down() of cylinder.py is given here."""


def main(argv=None):
    """Run the command with the arguments of the command line, and return its exit status.

    0 where no finding is an error and 1 where one is. For arguments that cannot be used, and for a webapp
    that cannot be read, argparse exits with 2.
    """
    parser = argparse.ArgumentParser(
        prog="cylinder",
        description="Say what a Cylinder app does with a request, and what is wrong in it. Reads its "
        "source, and runs none of it.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {cylinder.__version__}")
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "app",
        nargs="?",
        help=f"the script that makes the app with get_app(), {DEFAULT_APP} where none is given, or the "
        "path of a webapp: the directory that its pages are in",
    )
    shared.add_argument(
        "--extras",
        type=extras_of,
        metavar="NAMES",
        help="the extra parameters that app_map() returns, as name,name, in place of what the script "
        "says: with it, a handler that asks for any other name is an error",
    )
    shared.add_argument(
        "--ignore", type=codes_of, default=(), metavar="CODES", help="the codes of findings to leave out"
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="command")
    explain = commands.add_parser("explain", parents=[shared], help="say which files answer a request")
    explain.add_argument("method", help="the HTTP method of the request, such as GET")
    explain.add_argument("url", help="its URL, or the path of one, such as /users/123")
    check = commands.add_parser("check", parents=[shared], help="look for what is wrong in the app")
    check.add_argument("--openapi", metavar="FILE", help="an OpenAPI document in JSON to hold it against")
    args = parser.parse_args(argv)
    # The app can be left out, so a script named where the method goes is the app of a request whose URL is
    # missing, as in "cylinder explain cylinder_main.py GET".
    if args.command == "explain" and os.path.isfile(args.method):
        parser.error(f"{args.method!r} is a file, and not a method: give the method and then the URL")
    if args.app is None and not os.path.isfile(DEFAULT_APP):
        parser.error(f"no {DEFAULT_APP} here: give the script that makes the app, or the path of a webapp")

    try:
        scope, findings = scope_of(args.app or DEFAULT_APP, args.extras)
        # with no site, what is wrong in app_map() is all there is to say
        lines, more = [], []
        if scope.site and args.command == "explain":
            lines, more = explain_request(scope, args.method.upper(), args.url)
        elif scope.site:
            lines, more = check_site(scope, args.openapi)
    # an OSError is a file or a directory of the webapp that cannot be read, which its message names
    except (UsageError, OSError) as unusable:
        parser.error(str(unusable))
    # a script that a handler imports is read twice, and says the same both times
    findings = [each for each in dict.fromkeys([*findings, *more]) if each.code not in args.ignore]
    printed = "\n".join([*lines, *report_of(scope, findings, args.command)])
    # A name that the output cannot encode is printed with escapes, and not raised as an error: the
    # output of a pipe on windows encodes little.
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    print(printed.encode(encoding, "backslashreplace").decode(encoding))
    return int(any(finding.level == "error" for finding in findings))


def extras_of(text):
    """Return the names in the value of --extras, with any spaces around them. One that no parameter can have is refused."""
    names = frozenset(filter(None, (name.strip() for name in text.split(","))))
    unusable = sorted(name for name in names if not name.isidentifier())
    if unusable:
        raise argparse.ArgumentTypeError(f"{unusable[0]!r} is not the name of a parameter")
    return names


def codes_of(text):
    """Return the codes in the value of --ignore. One that no finding has is refused, so a slip is seen."""
    codes = tuple(filter(None, (code.strip() for code in text.split(","))))
    unknown = [code for code in codes if code not in CODES]
    if unknown:
        message = f"no finding has the code {unknown[0]!r}; the codes are {', '.join(CODES)}"
        raise argparse.ArgumentTypeError(message)
    return codes


def site_of(path):
    """Return the Site that a path names: the webapp whose files are beside the path and beneath it."""
    given, name = os.path.split(os.path.normpath(path))
    # a path such as "." or ".." names its directory only once it is resolved
    if name in ("", os.curdir, os.pardir):
        given, name = os.path.split(os.path.abspath(path))
    # resolved as find_levels() of cylinder.py resolves it, so that the paths it makes start with this one
    directory = os.path.realpath(given or os.curdir)
    if name not in cylinder.load_directory(directory).names:
        raise UsageError(f"there is no webapp named {name!r} in {directory}")
    return Site(directory, name, given)


def scope_of(path, extras):
    """Return (scope, findings) for what a path names, and what is wrong in the script that makes the app.

    A file is that script: see app_of(). Anything else is the path of a webapp. extras is what --extras
    names, which takes the place of what the script says. Every directory of the site is listed once here.
    """
    # an app imports its modules from the directory of its script, which is the one it is run in
    modules = Modules(os.path.dirname(path) if os.path.isfile(path) else "", read_source)
    if os.path.isfile(path):
        site, read, abort_extra, findings = app_of(path, modules)
    elif path.endswith(".py") and not os.path.exists(path):
        raise UsageError(f"there is no script {path}")
    else:
        site, read, abort_extra, findings = site_of(path), None, None, []
    levels = [level for levels in (directories_of(site) if site else ()) for level in levels]
    placeholders = {
        level.name[1:-1] for level in levels if level.segments and level.name in level.listing.placeholders
    }
    hooks = [
        read_source(f"{level.directory}{os.sep}{entry}").main
        for level in levels
        for entry, role in level.files
        if role == ("hook", "early")
    ]
    checked = {
        name for hook in hooks if isinstance(hook, ast.AST) for name in sum(parameters_of(hook), [])
    }
    extras = read if extras is None else extras
    return Scope(site, extras, abort_extra, placeholders, checked, Counter(), set(), modules), findings


def shown(site, path):
    """Return a path as it is printed: one in the site starts with the directory the command was given.

    Its parts have "/" between them on every system, as the parts of a URL have.
    """
    if site is None or not path.startswith(f"{site.directory}{os.sep}"):
        return path
    inside = path[len(site.directory) :].lstrip(os.sep)
    # normpath() takes out a "." that a directory such as Path(__file__).parent can start with
    return os.path.normpath(os.path.join(site.given, inside)).replace(os.sep, "/")


def report_of(scope, findings, command):
    """Return the lines that end what a command prints: its findings, and what it took for granted."""
    placed = sorted(
        (shown(scope.site, each.path), each.line or 0, each.code, each.message, each.level)
        for each in findings
    )
    lines = [
        f"{path}{f':{line}' if line else ''}: {level}: {message} [{code}]"
        for path, line, code, message, level in placed
    ]
    counts = Counter(finding.level for finding in findings)
    found = ", ".join(f"{count} {level}{'s' * (count > 1)}" for level, count in sorted(counts.items()))
    lines.append(f"Found {found or 'nothing wrong'}.")
    if scope.assumed and command == "check":
        names = ", ".join(f"{name} ({count})" for name, count in sorted(scope.assumed.items()))
        lines.append(f"Taken to be extras from app_map(), with the files that ask for each: {names}.")
        lines.append(
            "Give the script that makes the app, or name them with --extras: then any other is an error."
        )
    return lines


# The app that a script makes


def app_of(path, modules):
    """Return (site, extras, abort_extra, findings) for the app that a script makes, read from its source.

    The app is the one that the script calls get_app() or get_asgi_app() for, and app_map() is the def that
    the call is given by name, or else the def named app_map. site is None where every request is a 500, as
    the findings say, and extras and abort_extra are None where the script does not write them out. A
    webapp that only running the script would tell, as one from a table, is a UsageError: then the path of
    the webapp is given in place of the script.
    """
    source = read_source(path)
    if source.error:
        return None, None, None, [syntax_error(path, source.error)]
    call, function = app_map_of(source.tree)
    if function is None:
        raise UsageError(f"{path} has no def of app_map() to read: {INSTEAD}")
    returning, tree = function, source.tree
    if not any(isinstance(node, ast.Return) for node in own_nodes(function)):
        # one that is closed for now, by an abort() at its top, still has the webapp after it
        tree = read_source(path, whole=True).tree
        returning = app_map_of(tree)[1] or function
    sites, extras, findings = returned_by(path, returning, tree)
    findings += [
        *app_map_findings(path, function),
        *shared_findings(path, source.tree),
        *code_findings(path, source.tree, modules),
        *unused_import_findings(path, source.tree, modules),
    ]
    if len(sites) > 1:
        raise UsageError(f"app_map() in {path} returns more than one webapp: {INSTEAD}")
    if not sites and not any(finding.level == "error" for finding in findings):
        raise UsageError(f"cannot tell from {path} what app_map() returns: {INSTEAD}")
    site = None
    if sites:
        (given, name), line = sites.popitem()
        site = Site(os.path.realpath(given or os.curdir), name, given)
        # find_levels() of cylinder.py says whether a server can use the two, in its own words
        with levels_found(site, [], ()) as (_, _, refusal):
            if refusal:
                findings.append(error("app-map", path, refusal, line))
                site = None
    return site, extras, abort_extra_of(call, source.tree), findings


def app_map_of(tree):
    """Return (call, app_map) for a script: its first call of get_app() or get_asgi_app(), and app_map().

    Either is None where the script has none. app_map() is the def of the name that the call is given, or
    else of app_map, and is None too where the script has more than one def of that name.
    """
    call, name = None, "app_map"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and name_of(node) in ("get_app", "get_asgi_app"):
            call = node
            break
    if call:
        given = (
            call.args[0] if call.args else {each.arg: each.value for each in call.keywords}.get("app_map")
        )
        name = given.id if isinstance(given, ast.Name) else name
    defs = [node for node in ast.walk(tree) if isinstance(node, FUNCTIONS) and node.name == name]
    return call, defs[0] if len(defs) == 1 else None


def returned_by(path, function, tree):
    """Return (sites, extras, findings) for what the return statements of app_map() give back.

    sites is {(site_dir, site_name): line}, where site_dir starts with the directory of the script as it
    was given, and extras is the names of the extras of every return, or None where one of them does not
    write its extras out. A return that only running the script would tell raises UsageError.
    """
    sites, extras, findings = {}, frozenset(), []
    # __file__ is the path of the script, which Python makes absolute, so that a parent of its directory is
    # the directory above it
    here = os.path.abspath(path)
    for node in own_nodes(function):
        if not isinstance(node, ast.Return):
            continue
        value = assigned(node.value, tree) if node.value else ast.Constant(None)
        what = wrong_shape(path, value)
        if what:
            message = (
                f"app_map() returns {what}, and not (site_dir, site_name) or (site_dir, site_name, extras)"
            )
            findings.append(error("app-map", path, message, node.lineno))
            continue
        site_dir, name, *rest = value.elts
        if from_request(site_dir, anywhere=True) or from_request(name, anywhere=True):
            message = "app_map() takes the webapp from the request, so a client chooses it: look it up in a table"
            findings.append(error("app-map", path, message, node.lineno))
            continue
        written = path_value(site_dir, tree, here), path_value(name, tree, here)
        if None in written:
            raise UsageError(f"cannot tell from {path} which webapp app_map() returns: {INSTEAD}")
        # a relative path is one from the directory of the script, as it is when the server is started there
        sites[from_here(os.path.join(os.path.dirname(path), written[0])), written[1]] = node.lineno
        named = extras_value(rest[0] if rest else None, tree)
        taken = sorted(set(OWN_PARAMETERS).intersection(named or ()))
        if taken:
            message = (
                f"app_map() gives the extra {taken[0]!r}, which has the name of a parameter of Cylinder's"
            )
            findings.append(error("app-map", path, message, node.lineno))
        extras = None if extras is None or named is None else extras | named
    return sites, extras, findings


def wrong_shape(path, value):
    """Return words for what one return of app_map() gives back, where it is not two or three values, or None.

    What only running the script would tell, such as what a call returns, raises UsageError.
    """
    is_sequence = isinstance(value, (ast.Tuple, ast.List))
    if is_sequence and len(value.elts) in (2, 3):
        return None
    what = f"{len(value.elts)} values" if is_sequence else kind_of(value)
    if what is None:
        raise UsageError(f"cannot tell from {path} what app_map() returns: {INSTEAD}")
    return what


def app_map_findings(path, function):
    """Yield what is wrong in app_map() but what it returns: what it asks for, what it reads, how it ends."""
    required, optional = parameters_of(function)
    for name in required:
        if name not in APP_MAP_PARAMETERS:
            message = f"app_map() asks for {name!r}, which Cylinder does not pass it"
            yield error("parameter", path, message, function.lineno)
    if "request" in required + optional:
        yield from body_findings(path, function, is_first=True)
    yield from attribute_findings(path, function)
    end = end_of(function.body)
    if end:
        yield end_finding("app-map", path, end, "app_map()", "the webapp")


def abort_extra_of(call, tree):
    """Return the statuses that the abort_extra of get_app() gives a class, or None where it is not written out."""
    # None is the name of **options, which may hold it
    if call is None or any(keyword.arg is None for keyword in call.keywords):
        return None
    given = {keyword.arg: keyword.value for keyword in call.keywords}
    match assigned(given.get("abort_extra", ast.Constant(None)), tree):
        case ast.Constant(value=None):
            return frozenset()
        case ast.Dict(keys=keys) if all(
            isinstance(key, ast.Constant) and type(key.value) is int for key in keys
        ):
            return frozenset(key.value for key in keys)
    return None


def assigned(node, tree):
    """Return what a name stands for, where a script gives it a value once and changes nothing in it, or None.

    Anything but a name is returned as it is.
    """
    if not isinstance(node, ast.Name):
        return node
    values = []
    for each in ast.walk(tree):
        match each:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=value)
            ) if name == node.id and value is not None:
                values.append(value)
    return values[0] if len(values) == 1 and not changes(tree, node.id) else None


def path_value(node, tree, here):
    """Return the str that a script writes out for a path or a name, or None where only running it would tell.

    here is the absolute path of the script, which __file__ stands for. A path is made of str, __file__, and
    what pathlib and os.path make of them.
    """
    match node:
        case ast.Constant(value=str() as written):
            return written
        case ast.Name(id="__file__"):
            return here
        case ast.Name():
            value = assigned(node, tree)
            return None if value is None else path_value(value, tree, here)
        case ast.Attribute(value=inner, attr="parent"):
            return parent_of(path_value(inner, tree, here), 1)
        case ast.Subscript(
            value=ast.Attribute(value=inner, attr="parents"), slice=ast.Constant(value=int() as above)
        ) if above >= 0:
            return parent_of(path_value(inner, tree, here), above + 1)
        case ast.Call(func=ast.Attribute(attr="dirname"), args=[inner]):
            inner = path_value(inner, tree, here)
            return None if inner is None else os.path.dirname(inner)
        case ast.Call(func=ast.Attribute(value=inner, attr="resolve" | "absolute"), args=[]):
            return path_value(inner, tree, here)
        case ast.Call(func=ast.Attribute(value=inner, attr="joinpath"), args=more):
            parts = [inner, *more]
        case ast.BinOp(left=left, op=ast.Div(), right=right):
            parts = [left, right]
        case ast.Call(args=parts) if name_of(node) in PATH_MAKERS:
            pass
        case _:
            return None
    values = [path_value(part, tree, here) for part in parts]
    return os.path.join(*values) if values and None not in values else None


def parent_of(path, levels):
    """Return the directory some levels above a path, as Path.parent finds it, where "." is its own parent."""
    if path is None:
        return None
    for _ in range(levels):
        path = os.path.dirname(os.path.normpath(path)) or os.curdir
    return path


def from_here(path):
    """Return a path as the command prints it: from the working directory where it is beneath it, and whole
    where it is not. A relative path stays relative, as it was given.
    """
    if not os.path.isabs(path):
        return os.path.normpath(path)
    try:
        relative = os.path.relpath(path)
    # windows has no path from one drive to another
    except ValueError:
        return path
    return path if relative == os.pardir or relative.startswith(os.pardir + os.sep) else relative


def extras_value(node, tree):
    """Return the names of the extras in what app_map() returns, or None where only running it would tell."""
    match node:
        case None | ast.Constant(value=None):
            return frozenset()
        case ast.Dict(keys=keys) if all(
            isinstance(key, ast.Constant) and isinstance(key.value, str) for key in keys
        ):
            return frozenset(key.value for key in keys)
        case ast.Call(func=ast.Name(id="dict"), args=[], keywords=keywords) if all(
            each.arg for each in keywords
        ):
            return frozenset(each.arg for each in keywords)
        case ast.Name():
            value = assigned(node, tree)
            return None if value is None else extras_value(value, tree)
    return None


def kind_of(node):
    """Return words for what an expression gives, where its syntax alone tells, or None."""
    match node:
        case ast.Constant(value=value):
            return repr(value)
        case (
            ast.Dict()
            | ast.DictComp()
            | ast.List()
            | ast.ListComp()
            | ast.Set()
            | ast.SetComp()
            | ast.Tuple()
        ):
            return f"a {type(node).__name__.removesuffix('Comp').lower()}"
        case ast.JoinedStr():
            return "a str"
        case ast.Call() if name_of(node) in ("Response", "redirect"):
            return "a new Response"
    return None


def is_text(node):
    """Return True if an expression is a str or bytes as it is written: a body that main() can return."""
    is_constant = isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes))
    return is_constant or isinstance(node, ast.JoinedStr)


def changes(root, name):
    """Return True if code beneath a node changes what a name holds: an item of it, or with append() and the like."""
    for node in ast.walk(root):
        match node:
            case ast.Subscript(value=ast.Name(id=changed), ctx=ast.Store() | ast.Del()) if changed == name:
                return True
            case ast.Call(func=ast.Attribute(value=ast.Name(id=changed), attr=attr)) if changed == name:
                if attr in CHANGERS:
                    return True
    return False


# What a server does with a request


@contextlib.contextmanager
def levels_found(site, segments, extras):
    """Find the levels of a URL as run_files() of cylinder.py does, and yield (levels, params, refusal).

    The levels stay in request_state for as long as the with statement runs, where the functions of
    cylinder.py look for them. params has every name that a file can ask for at the URL. refusal is what
    find_levels() says of the site or of a placeholder that it refuses, or None: a server answers such a
    request with a 500 before any hook runs, with the error handler and the late hooks of the levels above.
    """
    state = SimpleNamespace(request_id="", levels=[], segments=segments)
    params = dict.fromkeys((*OWN_PARAMETERS, *extras)) | {"remainder": list(segments)}
    token = cylinder.request_state.set(state)
    try:
        refusal = None
        try:
            cylinder.find_levels(site.directory, site.name, segments, params)
        except ValueError as refused:
            refusal = str(refused)
        yield state.levels, params, refusal
    finally:
        cylinder.request_state.reset(token)


def route_of(site, method, url_path, extras):
    """Return the Route of a request: the files that run_files() of cylinder.py runs for it, in its order.

    early and late are the hooks as they run, page is the page handler or None, and handlers is {status:
    path} for the closest error handler of each status on the path. Where no page serves the request,
    status is the one that it is answered with, and allow the methods of its Allow header, if it has one.
    """
    segments = cylinder.get_url_segments(url_path)
    is_canonical = url_path.removeprefix("/") == "/".join(segments)
    with levels_found(site, segments, extras) as (levels, params, refusal):
        early, page, status, allow = [], None, HTTPStatus.INTERNAL_SERVER_ERROR.value, None
        if refusal is None:
            early, page, methods = cylinder.get_processors(method, is_canonical, params)
            status, allow = (None, None) if page else turned_down(methods, is_canonical)
        late = list(cylinder.find_files("hook.late"))
        handlers = error_handlers(levels)
    return Route(levels, params, refusal, early, page, late, handlers, status, allow, is_canonical)


def turned_down(methods, is_canonical):
    """Return (status, allow) for a request that no page serves, as turn_down() of cylinder.py answers."""

    def abort(status, valid_methods=None):
        raise TurnedDown(status, valid_methods)

    try:
        cylinder.turn_down(abort, methods, is_canonical)
    except TurnedDown as answer:
        return answer.args
    raise AssertionError("turn_down() aborts every request that it is asked about")


def error_handlers(levels):
    """Return {status: path} for the error handlers on the levels of a request: the closest for a status.

    A status is looked for as answer_error() of cylinder.py looks for it, written as the number that it is.
    """
    written = {
        entry[len(name) + 1 : -3]
        for _, name, listing in levels
        for entry in listing.kinds
        if entry.startswith(f"{name}.") and entry.endswith(".py")
    }
    statuses = sorted(int(each) for each in written if each.isdecimal() and str(int(each)) == each)
    found = {status: next(cylinder.find_files(status), None) for status in statuses}
    return {status: path for status, path in found.items() if path}


# The levels and the files of a site


def directories_of(site):
    """Yield the levels in each directory of a site that a URL can lead into, as a list for each directory.

    The first list has the site alone, which is one name in the directory that holds it. After it, a level
    is yielded for every name in a directory, whatever is named for it. A directory with nothing in it has
    no list.
    """
    todo = [(site.directory, None)]
    while todo:
        directory, above = todo.pop()
        listing = cylinder.load_directory(directory)
        files = files_by_name(listing)
        if above is None:
            levels = [Level(directory, site.name, listing, [], files.get(site.name, []))]
        else:
            # A directory that is named as a handler file is, such as v1.2.py, is named for less than its
            # name. A URL still leads into it under its whole name, unless a placeholder stands for that:
            # see find_levels() and find_placeholder() of cylinder.py.
            whole = (
                () if listing.placeholders else (e for e, kind in listing.kinds.items() if kind == "dir")
            )
            names = sorted(listing.names.union(whole))
            levels = [
                Level(directory, name, listing, [*above, name], files.get(name, [])) for name in names
            ]
        if levels:
            yield levels
        # In reverse, so that the directories are taken from the end of the list in their order. Python
        # writes the bytecode of what it compiles into __pycache__, which has no handler file in it.
        for level in reversed(levels):
            is_cache = level.name == "__pycache__"
            if listing.kinds.get(level.name) == "dir" and can_be_a_segment(level.name) and not is_cache:
                todo.append((path_of(level), level.segments))


def files_by_name(listing):
    """Return {name: [(filename, role)]} for the handler files in a listing, under the name of each."""
    found = {}
    for entry in sorted(listing.kinds):
        name = cylinder.handler_suffix.sub("", entry)
        if name != entry and listing.kinds[entry] == "file":
            found.setdefault(name, []).append((entry, role_of(entry[len(name) + 1 : -3])))
    return found


def role_of(suffix):
    """Return (kind, detail) for what follows the name in the filename of a handler file, up to its ".py".

    ("page", "get") for "page.get", ("hook", "early") for "hook.early", and ("status", "404") for "404". A
    page whose method no request can have, as in admin.page.GET.py, is ("misnamed", "GET").
    """
    kind, _, detail = suffix.partition(".")
    if kind in ("page", "tree") and not re.fullmatch("[a-z]+", detail):
        return "misnamed", detail
    return (kind, detail) if detail else ("status", kind)


def path_of(level):
    """Return the path that the files of a level start with, as find_levels() of cylinder.py makes it."""
    return f"{level.directory}{os.sep}{level.name}"


def can_be_a_segment(name):
    """Return True if a URL can have a segment of this name: see get_url_segments() of cylinder.py."""
    return name not in ("", ".", "..") and "\\" not in name


def read_source(path, whole=False):
    """Return the Source of a handler file, compiled as get_code() of cylinder.py does, and never run.

    Its tree is without the code that is never reached, which no request can go wrong in, unless it is
    asked for whole.
    """
    with open(path, "rb") as file:
        data = file.read()
    try:
        # a warning of the compiler is the server's to give, and is not one about this command
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(data, path, "exec", dont_inherit=True)
            tree = ast.parse(data, path)
    # a RecursionError is what python has for code that is nested too deep for it
    except (SyntaxError, ValueError, RecursionError) as does_not_compile:
        return Source(None, None, does_not_compile)
    if not whole:
        drop_unreachable(tree)
    mark_what_passes(tree)
    return Source(tree, main_of(tree), None)


def drop_unreachable(tree):
    """Take out of a syntax tree what comes after a statement that is sure to leave its block.

    A statement with a yield stays, since a def with one is a generator, whether it is reached or not. The
    blocks inside another come before it, so that a break which is never reached ends no loop, and so that
    leaves() finds is_last on each statement inside the one that it is asked about. The tree keeps the names
    in each part that is taken out, as {first line: names} in unreached.
    """
    is_own, tree.unreached = has_own_abort(tree), {}
    for node in reversed(list(ast.walk(tree))):
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)
            # the body of a lambda is an expression, and not the list of statements that a block is
            if isinstance(block, list):
                end = next((at for at, each in enumerate(block, 1) if each.is_last), len(block))
                rest = block[end:]
                block[end:] = filter(has_yield, rest)
                gone = [each for each in rest if not has_yield(each)]
                if gone:
                    tree.unreached[gone[0].lineno] = names_in(ast.Module(gone, []))
        if isinstance(node, ast.stmt):
            # the one expression that leaves() takes to be the last is a call of abort()
            node.is_last = leaves(node) and not (is_own and isinstance(node, ast.Expr))


def has_yield(statement):
    """Return True if a statement has a yield in it."""
    return any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in ast.walk(statement))


def main_of(tree):
    """Return what a handler file names main: its def, STATIC, UNKNOWN, or None where it names nothing so.

    Only a def at the top of the file, with no decorator, has parameters and a body that can be read. Where
    anything else could have given main its value, a decorator or a string "main" included, the answer is
    UNKNOWN, so that a file is said to have no main() only when it cannot have one.
    """
    found = None
    for node in tree.body:
        match node:
            case ast.FunctionDef(name="main", decorator_list=[]):
                found = node
            case ast.AsyncFunctionDef(name="main", decorator_list=[]):
                found = node
            case ast.ImportFrom(module="cylinder", level=0, names=[ast.alias("static_file", "main")]):
                found = STATIC
            case _ if any(may_name_main(inner) for inner in ast.walk(node)):
                found = UNKNOWN
    return found


def may_name_main(node):
    """Return True if a node of a syntax tree could be what gives the name main a value."""
    match node:
        case ast.FunctionDef(name="main") | ast.AsyncFunctionDef(name="main") | ast.ClassDef(name="main"):
            return True
        case ast.Name(id="main", ctx=ast.Store()) | ast.Constant(value="main") | ast.keyword(arg="main"):
            return True
        case ast.MatchAs(name="main") | ast.MatchStar(name="main") | ast.MatchMapping(rest="main"):
            return True
        case ast.alias(name=name, asname=asname):
            return name == "*" or (asname or name.partition(".")[0]) == "main"
    return False


def parameters_of(function):
    """Return (required, optional): the parameters of a def with no default value, and those with one.

    *args and **kwargs are in neither: run_func_with_dict() of cylinder.py passes them nothing.
    """
    args = function.args
    in_place = [*args.posonlyargs, *args.args]
    first_default = len(in_place) - len(args.defaults)
    by_name = list(zip(args.kwonlyargs, args.kw_defaults))
    required = in_place[:first_default] + [arg for arg, default in by_name if default is None]
    optional = in_place[first_default:] + [arg for arg, default in by_name if default is not None]
    return [arg.arg for arg in required], [arg.arg for arg in optional]


# What is wrong in a site


def check_site(scope, document):
    """Return (lines, findings) for the whole of a site, and for an OpenAPI document where one is given."""
    findings, count = [], 0
    for levels in directories_of(scope.site):
        names = {level.name for level in levels}
        findings += link_findings(levels[0].directory, levels[0].listing, names)
        for level in levels:
            count += len(level.files)
            findings += findings_at(scope, level)
    # a module that another one imports is added to these as that one is checked
    modules = scope.modules.sources
    for path, source in modules:
        if source.error:
            findings.append(syntax_error(path, source.error))
        else:
            findings += code_findings(path, source.tree, scope.modules)
    if document:
        findings += openapi_findings(scope, document)
    site = shown(scope.site, f"{scope.site.directory}{os.sep}{scope.site.name}")
    beside = f", and {len(modules)} module{'s' * (len(modules) != 1)}" if modules else ""
    return [f"Read {count} handler file{'s' * (count != 1)} of {site}{beside}."], findings


def findings_at(scope, level, only=None):
    """Yield what is wrong at a level: in its name, and in the handler files named for it.

    only is the paths of the files to read, where not all of them are asked about.
    """
    if not can_be_a_segment(level.name):
        message = f"is never reached: no URL has a segment named {level.name!r}"
        for entry, _ in level.files or [(level.name, None)]:
            yield warning("filename", f"{level.directory}{os.sep}{entry}", message)
        return
    yield from name_findings(scope, level)
    with levels_found(scope.site, level.segments, scope.extras or ()) as (_, params, refusal):
        available = None if refusal else frozenset(params)
    if refusal and refusal not in scope.refused:
        scope.refused.add(refusal)
        yield error("placeholder", level.directory, f"a URL that goes through it is a 500: {refusal}")
    for entry, role in level.files:
        path = f"{level.directory}{os.sep}{entry}"
        if only is None or path in only:
            yield from file_findings(scope, level, path, role, available)


def link_findings(directory, listing, names):
    """Yield a finding for each link in a directory that is named for one of the names.

    A listing of cylinder.py has no link in it, so what is in the directory and not in the listing is one.
    """
    for entry in sorted(set(os.listdir(directory)) - set(listing.kinds)):
        name = cylinder.handler_suffix.sub("", entry)
        if name not in names:
            continue
        nothing = "is a link, and nothing is found through a link"
        if name == entry:
            yield warning("link", f"{directory}{os.sep}{entry}", nothing)
        else:
            yield error("link", f"{directory}{os.sep}{entry}", f"{nothing}: it never runs")


def name_findings(scope, level):
    """Yield what is wrong with the name of a level, whatever the files named for it hold."""
    name, listing, path = level.name, level.listing, path_of(level)
    is_file = listing.kinds.get(name) == "file"
    is_like_a_handler = cylinder.handler_source.search(name) or misnamed_hook.search(name)
    if is_file and is_like_a_handler:
        yield warning("filename", path, "is named like a handler file and is not one, so it never runs")
    # the site is a name in the directory that holds it, where no placeholder stands for anything
    if not level.segments:
        return
    url, above = "/" + "/".join(level.segments), "/" + "/".join(level.segments[:-1])
    folder = os.path.basename(level.directory)
    if name == "index" and name in listing.pages:
        yield warning("index", path, f"serves {url}, and not {above}: Cylinder has no index files")
    # the files of a URL go beside its directory, and not in it as users/users.page.get.py is
    if name == folder and level.files:
        message = f"names {url}, and not {above}: the files of {above} go beside the directory {folder}"
        if any(kind == "hook" for _, (kind, _) in level.files):
            message += f", so its hook runs for {url} alone"
        yield warning("inside", path, message)
    # A python file that no request runs is a module, most likely, unless it is named as a handler file is
    # with nothing before the kind, as page.get.py. One that a page is named for is there to be served, as
    # main.py is beside main.py.page.get.py.
    if is_file and cylinder.handler_suffix.fullmatch(f".{name}"):
        message = f"has no name, so it never runs: the file for {above} is {folder}.{name}, beside the directory {folder}"
        yield warning("filename", path, message)
    elif is_file and not is_like_a_handler and name.endswith(".py") and name not in listing.pages:
        if is_sent(scope, level):
            reason = "and the file server above it sends its source to whoever asks"
        else:
            reason = "so it never runs: a module belongs beside the webapp"
        yield warning("module", path, f"is no handler file, {reason}")
    if name.startswith("{") and name.endswith("}") and name not in listing.placeholders:
        yield warning(
            "filename", path, "is not a placeholder: what is in the braces must be a Python identifier"
        )
    for placeholder in listing.placeholders:
        if takes_from(listing, name, placeholder):
            url = "/" + "/".join(level.segments)
            yield warning(
                "shadowed", path, f"{url} is a 404: this name takes it from {placeholder}, and has no page"
            )


def is_sent(scope, level):
    """Return True if the file that a level is named for is sent to whoever asks for its URL.

    It is where the page of that URL is the one-line file server, which a main() that calls static_file()
    itself is not seen to be. The file server sends nothing at a hidden path: see static_file() of
    cylinder.py.
    """
    route = route_of(scope.site, "GET", "/" + "/".join(level.segments), scope.extras or ())
    is_hidden = any(segment.startswith(".") for segment in level.segments)
    return bool(route.page) and not is_hidden and read_source(route.page).main is STATIC


def takes_from(listing, name, placeholder):
    """Return True if a name with no page of its own takes its URL from the pages of a placeholder.

    A hook or an error handler is all that is named for it: a directory or a file of that very name is
    taken to be meant.
    """
    has_pages = placeholder in listing.pages or listing.kinds.get(placeholder) == "dir"
    return has_pages and name != placeholder and name not in listing.pages and name not in listing.kinds


def file_findings(scope, level, path, role, available):
    """Yield what is wrong in one handler file, as far as its name and its source say.

    available is the names that its main() can ask for at the URL of its own level, or None where a
    placeholder on the way there is refused.
    """
    kind, detail = role
    if kind == "misnamed":
        message = f"is run for no request: a method is in lowercase letters, and {detail!r} is not"
        yield warning("filename", path, message)
        return
    if kind == "status":
        yield from status_findings(scope, path, detail)
    source = read_source(path)
    if source.error:
        yield syntax_error(path, source.error)
        return
    # one that is never reached gets the warning for that
    if source.main is None and read_source(path, whole=True).main is None:
        yield error("main", path, "has no main() for Cylinder to call")
        return
    yield from call_findings(scope, path, source.tree)
    yield from state_findings(path, source.tree)
    yield from async_findings(path, source.tree)
    yield from code_findings(path, source.tree, scope.modules)
    yield from unused_import_findings(path, source.tree, scope.modules)
    if source.main is STATIC:
        yield from static_findings(level, path, kind)
    if isinstance(source.main, ast.AST):
        yield from main_findings(scope, level, path, role, source, available)


def syntax_error(path, does_not_compile):
    """Return the finding for a file that does not compile, at its line where the error has one."""
    reason = getattr(does_not_compile, "msg", str(does_not_compile))
    return error("syntax", path, f"does not compile: {reason}", getattr(does_not_compile, "lineno", None))


def main_findings(scope, level, path, role, source, available):
    """Yield what is wrong in the main() of a handler file, which is a def that can be read."""
    function, (kind, detail) = source.main, role
    asked = sum(parameters_of(function), [])
    is_early = role == ("hook", "early")
    yield from parameter_findings(scope, path, function, available, runs_at_its_own_url(level, role))
    yield from return_findings(path, function)
    yield from placeholder_findings(path, function, scope.placeholders.intersection(asked))
    yield from cache_findings(path, role, function, asked)
    yield from attribute_findings(path, function)
    unchecked = scope.placeholders.intersection(asked).difference(() if is_early else scope.checked)
    # a statement that is put together in steps is found at each of them
    yield from dict.fromkeys(client_findings(path, function, unchecked))
    yield from remainder_findings(path, function)
    # a file whose main() is not passed the request has another thing by that name, if it has any
    if kind in ("hook", "status") and "request" in asked:
        yield from body_findings(path, source.tree, is_first=is_early)
    if is_early:
        yield from answer_findings(path, function)
    if kind == "tree":
        yield from tree_findings(path, function, source.tree, asked)
    if kind in ("page", "tree") and detail != "default":
        yield from method_findings(path, function, detail)
    if kind == "page" and "remainder" in asked:
        message = (
            "asks for remainder, which is always empty in a .page. file: name it .tree. to serve more"
        )
        yield warning("remainder", path, message, function.lineno)
    if "e" in asked and (is_early or kind in ("page", "tree")):
        message = (
            "asks for e, which is always None here: only an error handler and a late hook are given one"
        )
        yield warning("exception", path, message, function.lineno)


def status_findings(scope, path, written):
    """Yield a finding for an error handler whose status no error has: see cylinder.answer_error()."""
    status = int(written)
    if str(status) != written:
        reason = f"the handler of a {status} is looked for under the name .{status}.py"
    elif status in cylinder.redirects:
        reason = "a redirect runs no error handler"
    elif status in werkzeug.exceptions.default_exceptions or status in (scope.abort_extra or ()):
        return
    elif scope.abort_extra is not None:
        reason = f"the abort_extra of get_app() gives {status} no class, so nothing aborts with it"
    else:
        message = f"never runs unless the abort_extra of get_app() gives {status} a class"
        yield warning("error-status", path, message)
        return
    yield error("error-status", path, f"never runs: {reason}")


def runs_at_its_own_url(level, role):
    """Return True if a handler file is sure to run for the URL of its level, where no placeholder beneath has a value.

    A hook and a .page. file are. A .tree. file is unless a .page. file for its method serves that URL in
    its place: see find_page() of cylinder.py. Of the error handlers, only the one for a 404 is, which is
    the answer to that URL with a slash after it. An error of another status may only be raised beneath.
    """
    kind, detail = role
    if kind == "tree":
        return ("page", detail) not in level.listing.pages.get(level.name, ())
    return kind != "status" or detail == str(HTTPStatus.NOT_FOUND.value)


def parameter_findings(scope, path, function, available, is_asked_above):
    """Yield a finding for each parameter that main() must be passed and that no request has for it.

    A name that only an extra can be is counted in scope.assumed where the extras are not known. A
    placeholder beneath the file is an error only if is_asked_above: the file is sure to run for a URL
    that does not go through the placeholder.
    """
    required, _ = parameters_of(function)
    for name in required if available is not None else ():
        if name in available:
            continue
        if name in scope.placeholders:
            message = f"main() asks for {name!r}, which only a URL through {{{name}}} has"
            if is_asked_above:
                yield error("parameter", path, message, function.lineno)
            else:
                yield warning("parameter", path, message, function.lineno)
        elif scope.extras is None:
            scope.assumed[name] += 1
        else:
            message = f"main() asks for {name!r}, which nothing passes it"
            yield error("parameter", path, message, function.lineno)


def return_findings(path, function):
    """Yield a finding where main() does not return the response: see cylinder.validate_response()."""
    own = list(own_nodes(function))
    if any(isinstance(node, (ast.Yield, ast.YieldFrom)) for node in own):
        yield error(
            "return", path, "main() is a generator, so it does not return the response", function.lineno
        )
        return
    after_a_call = set(statements_after_a_call([function, *own]))
    for node in own:
        if isinstance(node, ast.Return) and node not in after_a_call and not is_text(node.value):
            what = "None" if node.value is None else kind_of(node.value)
            if what:
                message = f"returns {what}, and not the response or a str or bytes"
                yield error("return", path, message, node.lineno)
    end = end_of(function.body)
    if end:
        yield end_finding("return", path, end, "main()", "the response")


def end_finding(code, path, end, who, what):
    """Return the finding for where a function can end without returning what it has to.

    It is an error where the code is sure to end there once it gets there, and a warning where that turns on
    what the source does not tell: whether a loop ever ends, as one that returns or raises on its last turn
    does not, or whether no case of a match is taken, which can never happen where the cases are all there
    is, as for an enum.
    """
    if isinstance(end, LOOPS):
        return warning(
            code, path, f"{who} can end once this loop ends, without returning {what}", end.lineno
        )
    if isinstance(end, ast.Match):
        message = f"{who} can end where no case of this match is taken, without returning {what}"
        return warning(code, path, message, end.lineno)
    return error(code, path, f"{who} can end here without returning {what}", end.lineno)


def statements_after_a_call(nodes):
    """Yield each statement that comes right after a call in a block of one of the nodes.

    It is not reached where the call is abort(), which leaves the function, as end_of() takes a call to.
    """
    for node in nodes:
        for name in ("body", "orelse", "finalbody"):
            block = getattr(node, name, None)
            # the body of a lambda is an expression, and not the list of statements that a block is
            for before, after in zip(block, block[1:]) if isinstance(block, list) else ():
                if isinstance(before, ast.Expr) and isinstance(before.value, (ast.Call, ast.Await)):
                    yield after


def end_of(body):
    """Return the statement that a block can end on without leaving its function, or None if none is known.

    Only the shape of the code is read. A loop can finish, and a try can end where its body or a handler
    does, and a match where a case does or where none matches. A call is taken to leave the function, as
    abort() does, unless it is the logger's, the response's or print(), and so is a statement of any kind
    that is not named here.
    """
    last = body[-1]
    match last:
        case ast.If(orelse=[]):
            return last
        case ast.If():
            return surest(end_of(last.body), end_of(last.orelse))
        case ast.With() | ast.AsyncWith():
            return end_of(last.body)
        case ast.For() | ast.AsyncFor() | ast.While():
            return loop_end(last)
        case ast.Try() | ast.TryStar():
            return try_end(last)
        case ast.Match(cases=cases):
            ends = [end_of(case.body) for case in cases]
            return surest(*ends, None if any(map(matches_all, cases)) else last)
        case ast.Expr(value=ast.Call() as call) | ast.Expr(value=ast.Await(value=ast.Call() as call)):
            return last if returns_to_caller(call) else None
        case ast.Assign() | ast.AugAssign() | ast.AnnAssign() | ast.Expr() | ast.Pass():
            return last
    return None


def loop_end(loop):
    """Return the loop where the code after it can run, or None.

    A loop finishes when what it goes through runs out, or its test is false, and then its else runs, which
    can end too. A break goes past the else, and while True ends only by a break.
    """
    if is_endless(loop):
        return None
    return loop if breaks(loop) or not loop.orelse or end_of(loop.orelse) else None


def is_endless(loop):
    """Return True if a loop is a while True that no break ends."""
    is_always = (
        isinstance(loop, ast.While) and isinstance(loop.test, ast.Constant) and bool(loop.test.value)
    )
    return is_always and not breaks(loop)


def breaks(loop):
    """Return True if a loop's body has a break of its own, and not of a loop inside it.

    One in the else of a loop inside it is its own, since the inner loop is over by then. One in a def is
    always in a loop of that def.
    """
    todo = list(loop.body)
    while todo:
        node = todo.pop()
        if isinstance(node, ast.Break):
            return True
        todo.extend(node.orelse if isinstance(node, LOOPS) else ast.iter_child_nodes(node))
    return False


def try_end(statement):
    """Return where a try can end: its body, then its else, or a handler. A finally that leaves ends none."""
    if statement.finalbody and statement.finalbody[-1].is_last:
        return None
    body = end_of(statement.body)
    if body and statement.orelse:
        body = end_of(statement.orelse)
    return surest(body, *(end_of(handler.body) for handler in statement.handlers))


def surest(*ends):
    """Return the first of the ends of some branches that is sure, or else the first, or None: see end_finding()."""
    known = [end for end in ends if end is not None]
    return next(
        (end for end in known if not isinstance(end, (*LOOPS, ast.Match))), known[0] if known else None
    )


def leaves(statement):
    """Return True if a statement is sure never to go on to the one after it in its block.

    A with is not one, whatever is in it, since it can take the error that its body raises and go on. The
    statements inside it have their is_last from drop_unreachable(), which asks about them first: a chain of
    elif is an if in an if, and as deep as it is long.
    """

    def leaves_in(block):
        return any(each.is_last for each in block)

    match statement:
        case ast.Return() | ast.Raise() | ast.Break() | ast.Continue():
            return True
        case ast.Expr(value=value):
            return is_abort(value)
        case ast.If(body=body, orelse=orelse):
            return leaves_in(body) and leaves_in(orelse)
        case ast.Match(cases=cases):
            return any(map(matches_all, cases)) and all(leaves_in(case.body) for case in cases)
        case ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody):
            is_left = leaves_in(body) or leaves_in(orelse)
            return leaves_in(finalbody) or is_left and all(leaves_in(each.body) for each in handlers)
    return is_endless(statement)


def returns_to_caller(call):
    """Return True if a call is sure to return: one of the logger's or the response's, or print()."""
    func = call.func
    while isinstance(func, ast.Attribute):
        func = func.value
    if not isinstance(func, ast.Name):
        return False
    # print() itself, or a method of the logger or of the response, as logger.info() or response.headers.add()
    return func.id == "print" if func is call.func else func.id in ("logger", "response")


def body_findings(path, root, is_first):
    """Yield a finding where app_map(), a hook or an error handler reads the body of a request that is shallow.

    is_first is True for code that runs before any page, which no page can have read the body for. Code that
    sets shallow on anything is taken to say that it reads the body: the request may have another name there.
    """
    reads = []
    for node in ast.walk(root):
        match node:
            case ast.Attribute(attr="shallow", ctx=ast.Store()):
                return
            case ast.Attribute(value=ast.Name(id="request"), attr=attr) if attr in BODY_READERS:
                reads.append(node)
    if not reads:
        return
    first = min(reads, key=lambda node: node.lineno)
    message = f"reads request.{first.attr} without setting request.shallow = False first"
    if is_first:
        yield error("body", path, message, first.lineno)
    else:
        yield warning("body", path, f"{message}: a 500 where no page read the body", first.lineno)


def call_findings(scope, path, tree):
    """Yield what is wrong in the calls of abort() and set_cookie() in a file, as their arguments read."""
    is_own = has_own_abort(tree)
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Name(id="abort"), args=[ast.Constant(value=int() as status), *rest]):
                yield from () if is_own else abort_findings(scope, path, node, status, rest)
            case ast.Call(func=ast.Attribute(attr="set_cookie")):
                given = {*COOKIE_PARAMETERS[: len(node.args)], *(keyword.arg for keyword in node.keywords)}
                missing = [name for name in COOKIE_PROTECTIONS if name not in given]
                # None is the name of **options, which may hold any of them
                if missing and None not in given:
                    yield warning(
                        "cookie", path, f"set_cookie() is called without {', '.join(missing)}", node.lineno
                    )


def abort_findings(scope, path, node, status, rest):
    """Yield what is wrong in a call of abort() whose status is a number: see get_responder() of cylinder.py."""
    location = (
        rest[0] if rest else next((each.value for each in node.keywords if each.arg == "location"), None)
    )
    if rest[1:]:
        message = f"misuses abort({status}): it takes one argument after the status"
        yield raises("misuse", path, message, node)
    if status not in cylinder.redirects:
        if status in (scope.abort_extra or ()):
            return
        if status in werkzeug.exceptions.default_exceptions:
            # the class is given the description by name, and never by its place
            takes = inspect.signature(werkzeug.exceptions.default_exceptions[status])
            reason = misfit(takes.bind, [], node.keywords)
            # an abort_extra that is not known can give the status another class
            if reason and scope.abort_extra is not None:
                yield raises("misuse", path, f"misuses abort({status}): {reason}", node)
        elif scope.abort_extra is None:
            message = f"abort({status}) is a 500 unless the abort_extra of get_app() gives it a class"
            yield warning("abort-status", path, message, node.lineno)
        else:
            message = f"abort({status}) is a 500: the abort_extra of get_app() gives it no class"
            yield error("abort-status", path, message, node.lineno)
    # None is the name of **options, which may hold the location
    elif location is None and all(each.arg for each in node.keywords):
        yield error("redirect", path, f"abort({status}) needs the URL to redirect to", node.lineno)
    elif from_request(location):
        message = f"abort({status}) sends the visitor where the request says, which can be another site"
        yield warning("open-redirect", path, message, node.lineno)
    elif isinstance(location, ast.Constant) and local_path.match(str(location.value)):
        # a server routes the path with its escapes decoded, as explain_request() does
        url_path = urllib.parse.unquote(re.split("[?#]", location.value)[0], errors="replace")
        route = route_of(scope.site, "GET", url_path, scope.extras or ())
        if route.status == HTTPStatus.NOT_FOUND:
            message = f"redirects to {location.value}, which no page serves: a request for it is a 404"
            yield warning("location", path, message, node.lineno)


def answer_findings(path, function):
    """Yield a finding where an early hook answers a request without abort(), and the page runs after it."""
    own = list(own_nodes(function))
    if any(is_abort(node) for node in own):
        return
    for node in own:
        match node:
            case ast.Return(value=value) if is_text(value):
                message = "returns a body without abort(), so the page still runs, and its body takes this one's place"
                yield warning("answer", path, message, node.lineno)
            case (
                ast.Assign(targets=[ast.Attribute(value=ast.Name(id="response"), attr="data")])
                | ast.Call(func=ast.Attribute(value=ast.Name(id="response"), attr="set_data"))
            ):
                message = "puts a body on the response without abort(), so the page still runs, and its body takes this one's place"
                yield warning("answer", path, message, node.lineno)
            case ast.Assign(
                targets=[ast.Attribute(attr="status_code")], value=ast.Constant(value=int() as status)
            ):
                if status >= HTTPStatus.MULTIPLE_CHOICES:
                    message = f"sets the status {status} without abort(), so the page still runs"
                    yield warning("answer", path, message, node.lineno)


def state_findings(path, tree):
    """Yield a finding for what the top of a handler file keeps, which starts again on every request."""
    functions = [node for node in ast.walk(tree) if isinstance(node, FUNCTIONS)]
    again = "which starts again on every request: keep it in a module"
    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            yield warning(
                "state", path, f"keeps {', '.join(node.names)} in a global, {again}", node.lineno
            )
    for node in tree.body:
        decorators = {*map(name_of, getattr(node, "decorator_list", ()))}
        match node:
            # a class named main is what the file gives Cylinder to call: see main_of()
            case ast.ClassDef(name=name) if name != "main":
                message = (
                    f"defines the class {name}, which is made again for every request: put it in a module"
                )
            case ast.Assign(targets=[ast.Name(id=name)], value=value) if is_container(value):
                if not any(changes(function, name) for function in functions):
                    continue
                message = f"{name} is changed in a function, and {again}"
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if decorators & {
                "cache",
                "lru_cache",
            }:
                message = f"caches what {name}() returns, in a cache {again}"
            case _:
                continue
        yield warning("state", path, message, node.lineno)


def is_container(node):
    """Return True if an expression makes a list, a dict or a set, or one of their kin such as a deque."""
    return isinstance(node, (ast.Dict, ast.List, ast.Set)) or name_of(node) in CONTAINERS


def async_findings(path, tree):
    """Yield a finding where a file gives an async def to what runs a plain function only: see the async guide."""
    defs = {node.name: node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef)}
    generators = {
        name
        for name, node in defs.items()
        if any(isinstance(each, (ast.Yield, ast.YieldFrom)) for each in own_nodes(node))
    }
    never = "which never runs: a cleanup function is a plain function"
    streams = (
        "streams an async generator, which a server cannot send: a streamed body is a plain generator"
    )
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Attribute(attr="call_on_close"), args=[ast.Name(id=name)]) if (
                name in defs
            ):
                yield error(
                    "async", path, f"gives call_on_close() the async def {name}, {never}", node.lineno
                )
            case ast.AsyncFunctionDef() if "call_on_close" in map(name_of, node.decorator_list):
                yield error(
                    "async", path, f"gives call_on_close() the async def {node.name}, {never}", node.lineno
                )
            case ast.Assign(
                targets=[ast.Attribute(attr="response")], value=ast.Call(func=ast.Name(id=name))
            ):
                if name in generators:
                    yield error("async", path, streams, node.lineno)
            case ast.Assign(
                targets=[ast.Attribute(attr="response")], value=ast.GeneratorExp(generators=loops)
            ):
                if any(loop.is_async for loop in loops):
                    yield error("async", path, streams, node.lineno)


def placeholder_findings(path, function, placeholders):
    """Yield a finding where main() uses the value of a placeholder as a number, which a str never is."""
    own = list(own_nodes(function))
    # a placeholder that main() gives another value, as int() of it, is taken to be converted
    strings = placeholders - {
        node.id for node in own if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    }
    for node in own:
        match node:
            case ast.Compare(left=left, comparators=rest):
                operands = [left, *rest]
            case ast.BinOp(left=left, right=right):
                operands = [left, right]
            case _:
                continue
        used = [each.id for each in operands if isinstance(each, ast.Name) and each.id in strings]
        if used and any(
            isinstance(each, ast.Constant) and type(each.value) in (int, float) for each in operands
        ):
            message = (
                f"uses {used[0]} as a number, and the value of a placeholder is a str: convert it first"
            )
            yield warning("placeholder-str", path, message, node.lineno)


def tree_findings(path, function, tree, asked):
    """Yield a finding for a .tree. handler that reads nothing of the path, and answers every path beneath alike."""
    if "remainder" in asked:
        return
    for node in ast.walk(tree):
        match node:
            case ast.Attribute(value=ast.Name(id="request"), attr=attr) if attr in PATH_READERS:
                return
            # what a helper is given the request for may read the path
            case ast.Call(args=args, keywords=keywords):
                if any(
                    isinstance(each, ast.Name) and each.id == "request"
                    for each in [*args, *(k.value for k in keywords)]
                ):
                    return
    message = "answers every path beneath it alike: ask for remainder, and abort(404) for the ones it does not serve"
    yield warning("tree", path, message, function.lineno)


def method_findings(path, function, method):
    """Yield a finding for each if in a handler that asks for a method which its file does not serve."""
    served = ("GET", "HEAD") if method == "get" else (method.upper(),)
    for node in own_nodes(function):
        if isinstance(node, ast.If) and not any(branches_for(node.test, each)[0] for each in served):
            message = f"asks for a method that this file is not run for: it serves {' and '.join(served)}"
            yield warning("method", path, message, node.lineno)


def cache_findings(path, role, function, asked):
    """Yield a finding where a Cache-Control that lets a response be stored can reach an error or a redirect."""
    own = list(own_nodes(function))
    lines = sorted(node.lineno for node in own if lets_store(node))
    if not lines:
        return
    if role == ("hook", "late"):
        reads_status = any(
            isinstance(node, ast.Attribute) and node.attr in ("status_code", "status") for node in own
        )
        if not reads_status and "e" not in asked:
            message = "sets a Cache-Control that lets errors and redirects be stored too: check response.status_code"
            yield warning("cache", path, message, lines[0])
    elif role[0] in ("page", "tree"):
        stores = sorted((node for node in own if lets_store(node)), key=lambda node: node.lineno)
        for store in stores:
            later = abort_after(function, store)
            if later:
                message = (
                    f"sets a Cache-Control before the abort() on line {later}, which keeps it on the error"
                )
                yield warning("cache", path, message, store.lineno)
                return


def abort_after(function, node):
    """Return the line of an abort() that can run after a node of a function, or None.

    What can run after the statement that holds the node, before its block is done with, is looked at:
    see runs_after(). Where the block does not leave the function, so are the statements after the
    statement that holds the block, or after the loop that a break or a continue goes on from, and so on
    out to the body of the function. A loop that is continued can run out, and so into its else.
    """
    parents = {
        id(child): parent for parent in ast.walk(function) for child in ast.iter_child_nodes(parent)
    }
    statement = node
    while not isinstance(statement, ast.stmt):
        statement = parents[id(statement)]
    while statement is not function:
        holder = parents[id(statement)]
        reached, end = runs_after(statement, holder, parents)
        statement = goes_on_from(statement, holder, end, parents)
        if isinstance(end, ast.Continue):
            reached += statement.orelse
        aborts = sorted(inner.lineno for each in reached for inner in ast.walk(each) if is_abort(inner))
        if aborts or isinstance(end, (ast.Return, ast.Raise)):
            return aborts[0] if aborts else None
    return None


def goes_on_from(statement, holder, end, parents):
    """Return the statement after which the code goes on, once the block of holder that holds statement has
    ended with end.

    That is the loop around it after a break or a continue, the try or the match of a handler or a case,
    and holder itself otherwise. A break or a continue in the else of a loop is one of the loop around that.
    """
    if isinstance(end, (ast.Break, ast.Continue)):
        is_else = isinstance(holder, LOOPS) and any(each is statement for each in holder.orelse)
        loop = parents[id(holder)] if is_else else holder
        while not isinstance(loop, LOOPS):
            loop = parents[id(loop)]
        return loop
    return parents[id(holder)] if isinstance(holder, (ast.ExceptHandler, ast.match_case)) else holder


def runs_after(statement, holder, parents):
    """Return (reached, end): what can run after a statement before its block is done with, and the return,
    raise, break or continue that ends the block on the way, or None.

    The statements after it in its block run, up to the first of those. So do the handlers of a try whose
    body it is, which an error in the rest of the body leads to, and the finally of a try, which runs
    however its body, its else or a handler ends. Where nothing ends the block, the else of a loop or of a
    try whose body it is runs too. The other branches of an if or of a match do not.
    """
    blocks = (getattr(holder, name, None) or [] for name in ("body", "orelse", "finalbody"))
    block = next(block for block in blocks if any(each is statement for each in block))
    rest = block[[id(each) for each in block].index(id(statement)) + 1 :]
    ends = [
        index
        for index, each in enumerate(rest)
        if isinstance(each, (ast.Return, ast.Raise, ast.Break, ast.Continue))
    ]
    reached = rest[: ends[0] + 1] if ends else rest
    if isinstance(holder, TRIES) and block is holder.body:
        reached += holder.handlers
    if isinstance(holder, TRIES) and block is not holder.finalbody:
        reached += holder.finalbody
    if isinstance(holder, ast.ExceptHandler):
        reached += parents[id(holder)].finalbody
    if not ends and (isinstance(holder, LOOPS) or isinstance(holder, TRIES) and block is holder.body):
        reached += holder.orelse
    return reached, rest[ends[0]] if ends else None


def lets_store(node):
    """Return True if a statement sets a Cache-Control that lets a response be stored and used again."""
    match node:
        case ast.Assign(
            targets=[ast.Attribute(value=ast.Attribute(attr="cache_control"), attr=attr)], value=value
        ):
            is_off = isinstance(value, ast.Constant) and not value.value
            return attr in ("public", "max_age", "s_maxage", "immutable") and not is_off
        case ast.Assign(
            targets=[ast.Subscript(slice=ast.Constant(value=str() as key))],
            value=ast.Constant(value=str() as value),
        ):
            pass
        case ast.Call(
            func=ast.Attribute(attr="set" | "add" | "setdefault"),
            args=[ast.Constant(value=str() as key), ast.Constant(value=str() as value), *_],
        ):
            pass
        case _:
            return False
    return key.lower() == "cache-control" and bool(reusable.search(value))


def static_findings(level, path, kind):
    """Yield a finding for a handler file that is the file server and has nothing to send, or too much."""
    kinds, name = level.listing.kinds, level.name
    if kind == "tree" and not level.segments:
        yield warning(
            "static-root", path, "serves every file of the site that is not a handler file or hidden"
        )
    elif kind == "tree" and name not in kinds:
        yield warning(
            "static", path, f"serves the files beneath {name!r}, and nothing beside it has that name"
        )
    elif kind == "page" and kinds.get(name) != "file":
        yield warning("static", path, f"sends the file {name!r}, and no file beside it has that name")


# What a request runs, in words


def explain_request(scope, method, url):
    """Return (lines, findings) for one request: the files that answer it, and what is wrong in them."""
    site, url_path = scope.site, urllib.parse.unquote(url_parts.match(url)[1], errors="replace")
    route = route_of(site, method, url_path, scope.extras or ())
    pages = [route.page] if route.page else []
    paths = [*route.early, *pages, *route.late, *route.handlers.values()]
    sources = {path: read_source(path) for path in paths}
    width = max((len(shown(site, path)) for path in paths), default=0)

    def rows(label, files):
        return [
            f"  {label:<11} {shown(site, each):<{width}}  {signature_of(sources[each])}" for each in files
        ]

    lines = [f"{method} {url_path}", "", "Runs, in this order:", *rows("early hook", route.early)]
    lines += rows("page", pages) or [f"  {'page':<11} {answer_of(route)}"]
    lines += rows("late hook", route.late)
    if route.handlers:
        lines += ["", "Error handlers on its path, each for its status:"]
        for status, path in route.handlers.items():
            lines += rows(status, [path])
    lines += ["", *parameter_lines(scope, route, sources)]

    findings = []
    if route.refusal:
        message = f"the request is a 500 before any hook runs: {route.refusal}"
        findings.append(error("placeholder", route.levels[-1][0], message))
    for depth in range(len(route.levels)):
        level = level_of(route, depth)
        findings += link_findings(level.directory, level.listing, {level.name})
        findings += findings_at(scope, level, only=sources)
    return lines, findings


def level_of(route, depth):
    """Return the Level at a depth of the levels that a request was found to have."""
    path, name, listing = route.levels[depth]
    segments = [each for _, each, _ in route.levels[1 : depth + 1]]
    return Level(path[: -len(name) - 1], name, listing, segments, files_by_name(listing).get(name, []))


def answer_of(route):
    """Return the words for the answer to a request that no page serves."""
    if route.refusal:
        return "none is looked for: the request is a 500, as said below"
    answer = f"none serves it: the request is a {route.status}"
    if route.allow:
        answer += f", with Allow: {', '.join(route.allow)}"
    # a 501 is for the method, in whatever spelling the URL is
    if not route.is_canonical and route.status == HTTPStatus.NOT_FOUND:
        # with no page, the remainder is still every segment of the URL: see levels_found()
        answer += f", as a URL is served in one spelling only: /{'/'.join(route.params['remainder'])}"
    return answer


def signature_of(source):
    """Return the words for what a handler file names main, as explain prints them beside its path."""
    if source.error:
        return "does not compile"
    if source.main is None:
        return "has no main()"
    if source.main is STATIC:
        return "cylinder.static_file(request, response, abort)"
    if source.main is UNKNOWN:
        return "main is not a def that can be read here"
    return f"main({ast.unparse(source.main.args)})"


def parameter_lines(scope, route, sources):
    """Return the lines of explain that say where the values of the parameters come from.

    A placeholder that the URL does not go through is no extra: a file asks for it with a default value.
    """
    placeholders = {name[1:-1] for _, name, listing in route.levels[1:] if name in listing.placeholders}
    asked = set()
    for source in sources.values():
        if isinstance(source.main, ast.AST):
            asked.update(sum(parameters_of(source.main), []))
    lines = [f'Placeholder: {name} = "{route.params[name]}"' for name in sorted(placeholders)]
    if route.page and route.params["remainder"]:
        lines.append(f"Remainder: {route.params['remainder']}")
    extras = sorted(asked - scope.placeholders - set(OWN_PARAMETERS))
    if extras:
        lines.append(f"Asked of app_map(): {', '.join(extras)}")
    return [*lines, ""] if lines else []


# An OpenAPI document beside the site


def openapi_findings(scope, document):
    """Yield what differs between an OpenAPI document and a site.

    An operation of the document that no page serves is an error, and so is a page that the document
    leaves out: see unlisted_findings(). The two have a code each, so that a site with pages that are meant
    to stay out of the document can ignore the second alone. What a page says otherwise than its operation
    is a warning.
    """
    operations = operations_of(document)
    served = set()
    for url_path, method, statuses in operations:
        operation = f"{method.upper()} {url_path}"
        route = route_of(scope.site, method.upper(), url_path, scope.extras or ())
        if route.page:
            served.add(route.page)
            yield from operation_findings(document, operation, statuses, route)
        else:
            message = f"lists {operation}, which no page serves: a request for it is a {route.status}"
            yield error("openapi", document, message)
    start = shared_directory(url_path for url_path, _, _ in operations)
    yield from unlisted_findings(scope, document, served, start)


def shared_directory(url_paths):
    """Return the segments of the deepest directory that every one of some URL paths is in or beneath."""
    start = []
    # each path without its last segment, which names something in the directory of the path
    for same in zip(*(cylinder.get_url_segments(url_path)[:-1] for url_path in url_paths)):
        if len(set(same)) > 1:
            break
        start.append(same[0])
    return start


def unlisted_findings(scope, document, served, start):
    """Yield a finding for each .page. file that serves a method of a URL which the document does not list.

    Only the URLs beneath start are looked at: the directory that all of the document's paths are in. A
    page that is cylinder's file server is left out, since a file is not an operation. So is a page for a
    method that a document has no key for, as "default" and "purge" are, which it cannot list.
    """
    for levels in directories_of(scope.site):
        for level in levels:
            is_beneath = level.segments[: len(start)] == start and len(level.segments) > len(start)
            for entry, (kind, method) in level.files if is_beneath else ():
                path = f"{level.directory}{os.sep}{entry}"
                is_operation = kind == "page" and method in OPENAPI_METHODS and path not in served
                if is_operation and read_source(path).main is not STATIC:
                    operation = f"{method.upper()} /{'/'.join(level.segments)}"
                    yield error(
                        "openapi-unlisted", path, f"serves {operation}, which is not in {document}"
                    )


def operations_of(document):
    """Return [(path, method, statuses)] for the operations of an OpenAPI document, which is a JSON file.

    A path has the path of the first server before it, in whose URL each variable has its default value,
    and statuses is the keys of the responses of the operation. Only what is used here is read, and a file
    that it cannot be read from is a UsageError.
    """
    try:
        # utf-8-sig reads a file with a byte order mark too, as windows tools write one
        with open(document, encoding="utf-8-sig") as file:
            content = json.load(file)
        server = (content.get("servers") or [{"url": "/"}])[0]
        url = server["url"]
        for name, variable in server.get("variables", {}).items():
            url = url.replace(f"{{{name}}}", str(variable["default"]))
        # a relative URL is relative to where the document is served, which is taken to be the root
        base = urllib.parse.urlsplit(urllib.parse.urljoin("/", url)).path.rstrip("/")
        return [
            (base + url_path, method, set(item[method].get("responses", ())))
            for url_path, item in content["paths"].items()
            # a key of the paths that is not a path is an extension, such as "x-internal"
            if url_path.startswith("/")
            for method in OPENAPI_METHODS
            if method in item
        ]
    # Whatever the file holds where a document has something else: the user gave the file, and it is not
    # read any further.
    except (OSError, ValueError, LookupError, TypeError, AttributeError) as unreadable:
        message = f"{document} cannot be read as an OpenAPI document: {unreadable!r}"
        raise UsageError(message) from unreadable


def operation_findings(document, operation, statuses, route):
    """Yield what an operation of an OpenAPI document says otherwise than the page that serves it."""
    segments = cylinder.get_url_segments(operation.partition(" ")[2])
    for segment, (_, name, listing) in zip(segments, route.levels[1:]):
        is_parameter = segment.startswith("{") and segment.endswith("}")
        if is_parameter and name in listing.placeholders and segment != name:
            message = f"{operation} names a parameter {segment}, which the files name {name}"
            yield warning("openapi-parameter", document, message)
    aborted, assigned = statuses_in(route.page)
    answers = aborted | assigned
    method = operation.partition(" ")[0]
    for tree in filter(None, (read_source(hook).tree for hook in route.early)):
        answers |= {status for status in aborted_for(tree, method) if status >= HTTPStatus.BAD_REQUEST}
    missing = [status for status in sorted(answers) if not is_listed(status, statuses)]
    if missing:
        answers = ", ".join(map(str, missing))
        message = f"{operation} can answer with {answers}, which the document does not list for it"
        yield warning("openapi-status", document, message)


def aborted_for(node, method):
    """Yield the statuses, as numbers, that code beneath a node can abort with for a request of a method.

    Of an if that asks for the method of the request, only the branches that the method can take are read.
    """
    if isinstance(node, ast.If):
        body, orelse = branches_for(node.test, method)
        for each in [node.test, *(node.body if body else ()), *(node.orelse if orelse else ())]:
            yield from aborted_for(each, method)
        return
    match node:
        case ast.Call(func=ast.Name(id="abort"), args=[ast.Constant(value=int() as status), *_]):
            yield status
    for child in ast.iter_child_nodes(node):
        yield from aborted_for(child, method)


def branches_for(test, method):
    """Return (body, orelse): whether each branch of an if with this test can run for a request of a method.

    A test of equality that names the methods as written, as request.method in ("POST", "PUT"), decides it,
    and so does one that is joined to others with and. Any other test leaves both branches possible.
    """
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return all(branches_for(value, method)[0] for value in values), True
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id="request"), attr="method"), ops=[op], comparators=[named]
        ):
            names = named.elts if isinstance(named, (ast.Tuple, ast.List, ast.Set)) else [named]
            is_equality = isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn))
            if is_equality and all(isinstance(name, ast.Constant) for name in names):
                is_one = method in {name.value for name in names}
                is_asked = isinstance(op, (ast.Eq, ast.In))
                return is_one == is_asked, is_one != is_asked
    return True, True


def is_listed(status, statuses):
    """Return True if the responses of an operation have a status: its number, its range, or "default"."""
    return bool(statuses & {str(status), f"{status // 100}XX", "default"})


def statuses_in(path):
    """Return (aborted, assigned): the statuses that a file aborts with and those that it sets, as numbers.

    Only a status that the source gives as a number is found.
    """
    tree, aborted, assigned = read_source(path).tree, set(), set()
    for node in ast.walk(tree) if tree else ():
        match node:
            case ast.Call(func=ast.Name(id="abort"), args=[ast.Constant(value=int() as status), *_]):
                aborted.add(status)
            case ast.Assign(
                targets=[ast.Attribute(attr="status_code")], value=ast.Constant(value=int() as status)
            ):
                assigned.add(status)
    return aborted, assigned


if __name__ == "__main__":
    sys.exit(main())

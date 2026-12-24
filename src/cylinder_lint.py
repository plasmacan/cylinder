"""
What the cylinder command says of the code of a file, whatever the file is served for.

These are the slips that any Python file can have, such as a name that nothing defines, and the ones about
the request, the response and abort(), as every handler file has them. Each is read from the syntax tree of
a file, held against the source of the modules that it imports, and none of the app is run. What turns on
the name of a file or on its place in the site is in cylinder_cli.py, which calls this module.

What raises each time it runs is an error, and anything else is a warning. Both are left out where there is
doubt: a name counts as defined if anything in the file could define it, in whatever scope.
"""

import ast
import builtins
import contextlib
import importlib.util
import inspect
import os
import pathlib
import re
import sys
import types
from collections import Counter, namedtuple

import werkzeug.exceptions
import werkzeug.wrappers

# The most that the complexity of a function can be with no warning. It is the limit for Cylinder's own code,
# in pyproject.toml.
MOST_COMPLEX = 15
PYTHON = ".".join(map(str, sys.version_info[:2]))
# what gives a function one more way to go, with each case of a match: see complexity_of()
BRANCHES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
TRIES = (ast.Try, ast.TryStar)
# what a handler is passed, to look up what it has: some is set as the object is made, and is not of its class
PASSED = {"request": werkzeug.wrappers.Request({}), "response": werkzeug.wrappers.Response()}
# the classes of what abort() raises
HTTP_ERRORS = frozenset(
    (
        "HTTPException",
        "HTTPRedirect",
        *(each.__name__ for each in werkzeug.exceptions.default_exceptions.values()),
    )
)
ERRORS = HTTP_ERRORS | {
    name
    for name, each in vars(builtins).items()
    if isinstance(each, type) and issubclass(each, BaseException)
}
# Modules that the names a file asks for are looked up in. Those of Python have the same names on every system,
# as os and socket do not. An app has no module of its own by one of these names, as Cylinder needs Python's.
MODULES = frozenset(
    "cylinder base64 collections contextlib concurrent.futures copy csv dataclasses datetime decimal "
    "email.message email.utils enum functools hashlib hmac html http io itertools json logging math mimetypes "
    "operator os.path pathlib random re secrets shutil sqlite3 string tempfile textwrap threading traceback "
    "types typing urllib.error urllib.parse urllib.request uuid zoneinfo".split()
)
# what asks another server, and waits for as long as that takes unless it is given a timeout
CLIENTS = frozenset(
    ["urllib.request.urlopen"]
    + [f"requests.{name}" for name in "request get options head post put patch delete".split()]
)
# what gives a str, and what gives a number
RESULTS = {"str": "str"} | dict.fromkeys(("len", "int", "float", "round", "sum"), "number")
# what of a request holds each value as a str
HOLDERS = frozenset(("args", "form", "cookies", "headers"))
# with one of these a function tests a str, or drops the error of one that is no number
TESTS = frozenset(
    "isdigit isdecimal isnumeric isalnum startswith match fullmatch is_relative_to commonpath suppress".split()
)
# how an SQL statement starts, where a sentence starts with one capital letter
SQL = re.compile(
    r"\s*(?![A-Z][a-z])(?i:select\b.*\bfrom|insert\s+into|update\b.*\bset|delete\s+from)\b", re.DOTALL
)
FILE = "the path of a file, which it can lead anywhere: look it up, or use secure_filename()"
# the errors that what a finding of each code is of can raise, for an except to take
RAISED = {
    "undefined": {"NameError", "UnboundLocalError"},
    "attribute": {"AttributeError", "ImportError", "ModuleNotFoundError"},
    "misuse": {"TypeError", "AttributeError", "LookupError", "KeyError", "IndexError", "ValueError"},
    "remainder": {"AttributeError"},
}
# what an if asks for a part that only some versions of Python, or of a package, run
ASKS = frozenset(("version_info", "hexversion", "PY2", "PY3", "TYPE_CHECKING", "hasattr"))
# with one of these a function can read a variable that is not written out in it
READERS = frozenset(("eval", "exec", "locals", "vars"))

# one thing that is wrong, or may be: its level is "error" or "warning"
Finding = namedtuple("Finding", "level code path line message")


def error(code, path, message, line=None):
    """Return the Finding for what makes a request a 500, or keeps a file from ever running."""
    return Finding("error", code, path, line, message)


def warning(code, path, message, line=None):
    """Return the Finding for what is probably a mistake, and can be meant."""
    return Finding("warning", code, path, line, message)


def raises(code, path, message, node, is_sure=True):
    """Return the Finding for a line that is a 500 each time it runs, or a warning where that is not sure."""
    made = error if is_sure and code not in passes(node) else warning
    return made(code, path, message, node.lineno)


def passes(node):
    """Return the codes of the findings that are no 500 at a node, once mark_what_passes() has gone over it."""
    return getattr(node, "passes", ())


def mark_what_passes(tree):
    """Tell each node which errors are no 500 there: a try takes them, or it may not run, as an annotation may not."""
    hints = [getattr(node, field, None) for node in ast.walk(tree) for field in ("annotation", "returns")]
    asked = [node for node in ast.walk(tree) if isinstance(node, ast.If) and ASKS & names_in(node.test)]
    maybe = {node for part in (*hints, *asked) if part for node in ast.walk(part)}
    for code, errors in RAISED.items():
        for node in maybe | nodes_tried(tree, {*errors, "Exception", "BaseException"}):
            node.passes = {code, *passes(node)}


def code_findings(path, tree, own):
    """Yield what is wrong in the code of a file, but for what attribute_findings() says of its main().

    own is the modules of the app, as {name: what module_of() makes of it, or None}.
    """
    imports = imports_of(tree)
    yield from undefined_findings(path, tree)
    yield from module_findings(path, tree, imports, own)
    yield from abort_caught_findings(path, tree)
    yield from finally_findings(path, tree)
    yield from misuse_findings(path, tree, imports, own)
    yield from value_findings(path, tree)
    yield from waiting_findings(path, tree, imports)
    yield from no_effect_findings(path, tree)
    yield from condition_findings(path, tree)
    for line in tree.unreached:
        yield warning("unreachable", path, "is never reached: the code before it always leaves", line)
    for node in ast.walk(tree):
        if isinstance(node, FUNCTIONS):
            yield from unset_findings(path, node)
            yield from unused_findings(path, node, tree.unreached.values())
            complexity = complexity_of(node)
            if complexity > MOST_COMPLEX:
                message = (
                    f"{node.name}() has a complexity of {complexity}, and more than {MOST_COMPLEX} is hard to "
                    "follow and to test: move parts of it into functions of a module"
                )
                yield warning("complexity", path, message, node.lineno)


# The names in a file


def undefined_findings(path, tree):
    """Yield a finding for each name that a file uses, and that neither the file nor Python defines."""
    # gettext.install() gives every file the name _
    known = {"_", *names_bound(tree), *dir(builtins), *names_tried(tree, {"NameError"})}
    # an import from a module of a package gives the package the name of that module
    if path.endswith("__init__.py"):
        known.update(
            name for node in ast.walk(tree) for name in (getattr(node, "module", None) or "").split(".")
        )
    used = {}
    # the first use that is sure to be a 500, where there is one
    for node in sorted(ast.walk(tree), key=lambda node: "undefined" in passes(node)):
        if isinstance(node, ast.Name):
            used.setdefault(node.id, node)
    if "*" in known or defines_unseen(tree):
        return
    for name, node in used.items():
        # Python gives a module, a class and a method names such as __file__ and __class__
        if name not in known and not name.startswith("__"):
            message = f"uses {name}, which nothing in the file defines or imports: a 500 where it runs"
            yield raises("undefined", path, message, node)


def unset_findings(path, function):
    """Yield a finding for each variable that a function only ever adds to, so that there is nothing to add to."""
    times, own = Counter(names_bound(function)), list(own_nodes(function))
    outer = {name for node in own if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names}
    for node in own:
        match node:
            case ast.AugAssign(target=ast.Name(id=name)) if times[name] == 1 and name not in outer:
                message = (
                    f"adds to {name}, which {function.name}() gives no value first: a 500 where it runs"
                )
                yield raises("undefined", path, message, node)


def unused_import_findings(path, tree, own):
    """Yield a finding for each name that a file imports and never uses, but for one that Cylinder uses: main.

    The file is the script or a handler file, since a module can import a name for others. An import in an if,
    a try or a class can be there for something else, and that of a module of the app for what it does. A
    name in a str counts as used, as an annotation can be one, and so does one in code that is never reached.
    """
    used = {"main", "*"} | {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    used |= {node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)}
    hints = [getattr(node, field, None) for node in ast.walk(tree) for field in ("annotation", "returns")]
    used.update(
        *tree.unreached.values(), *(re.findall(r"\w+", ast.unparse(hint)) for hint in hints if hint)
    )
    bodies = [node.body for node in ast.walk(tree) if isinstance(node, (ast.Module, *FUNCTIONS))]
    for node in (
        node for body in bodies for node in body if isinstance(node, (ast.Import, ast.ImportFrom))
    ):
        source = getattr(node, "module", None)
        for alias in node.names if source != "__future__" else ():
            name, whole = next(names_bound(alias)), f"{source}.{alias.name}" if source else alias.name
            if name not in used and not name.startswith("_") and not own[whole]:
                yield warning("unused", path, f"imports {name}, and never uses it", node.lineno)


def unused_findings(path, function, unreached):
    """Yield a finding for each variable that a function gives a value by itself, and never reads.

    One that starts with an underscore is left out, which is how Python code says that it is not read. One in
    unreached, the sets of names in code that is never reached, may be read once that code is.
    """
    read, written = set().union(*unreached), {}
    for node in ast.walk(function):
        match node:
            case ast.Name(id=name, ctx=ast.Load() | ast.Del()):
                read.add(name)
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                read.update(names)
    for node in own_nodes(function):
        match node:
            case ast.Assign(targets=[ast.Name(id=name)]):
                written[name] = min(node.lineno, written.get(name, node.lineno))
            case ast.AnnAssign(target=ast.Name(id=name), value=ast.expr()):
                written[name] = min(node.lineno, written.get(name, node.lineno))
    for name, line in written.items():
        if name not in read and not name.startswith("_") and not READERS & read:
            yield warning("unused", path, f"{function.name}() sets {name}, and never reads it", line)


def names_bound(root):
    """Yield each name that code beneath a node defines, once for each time and in whatever scope.

    The name "*" stands for the names that an import of * defines.
    """
    for node in ast.walk(root):
        match node:
            case ast.alias(name=name, asname=asname):
                yield asname or name.partition(".")[0]
            case ast.Name(id=name, ctx=ast.Store()) | ast.arg(arg=name) | ast.MatchMapping(rest=str(name)):
                yield name
            # a def, a class, an except, a pattern of a match and a type parameter
            case ast.AST(name=str(name)):
                yield name


def names_in(root):
    """Return the names that code beneath a node uses, and those of the attributes that it asks for."""
    return {name_of(node) for node in ast.walk(root)}


def defines_unseen(tree):
    """Return True if a file can define a name that is not written out in it, as globals()["a"] = 1 does."""
    names = names_in(tree)
    used = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    used_at_top = {node.id for node in own_nodes(tree) if isinstance(node, ast.Name)}
    return (
        # a method can be named exec too
        not used.isdisjoint(("exec", "globals"))
        # only at the top do these have the names of the file
        or not used_at_top.isdisjoint(("vars", "locals"))
        or not names.isdisjoint(("global_enum", "_convert_"))
        # setattr(sys.modules[__name__], "a", 1)
        or names.issuperset(("modules", "__name__"))
    )


def names_tried(tree, errors):
    """Return the names in each try with an except for one of the errors, which is there in case one is missing."""
    return set(map(name_of, nodes_tried(tree, errors)))


def nodes_tried(tree, errors):
    """Return the nodes in each try beneath a node that has an except for one of the errors, or for every error."""
    return {
        inner
        for node in ast.walk(tree)
        if isinstance(node, TRIES)
        if any(handler.type is None or errors & names_in(handler) for handler in node.handlers)
        for inner in ast.walk(node)
    }


def has_own_abort(tree):
    """Return True if a file has an abort() that is not only the one Cylinder passes it: its own may return."""
    passed = sum(isinstance(node, ast.arg) and node.arg == "abort" for node in ast.walk(tree))
    return Counter(names_bound(tree))["abort"] > passed


# What a handler is passed


def attribute_findings(path, function):
    """Yield a finding for each attribute of the request and the response that is not there, or is misused.

    Werkzeug says which are there. One that the app sets itself is no exception, since an extra is the place
    for a value of its own. Only what main() or app_map() is passed is known to be a request or a response: a
    name that the function gives another value as well may be anything.
    """
    times = Counter(names_bound(function))
    passed = {node.arg for node in ast.iter_child_nodes(function.args) if isinstance(node, ast.arg)}
    owners = {name: known for name, known in PASSED.items() if name in passed and times[name] == 1}
    for node in ast.walk(function):
        for used in ast.iter_child_nodes(node):
            match used:
                case ast.Attribute(value=ast.Name(id=owner), attr=name) if owner in owners:
                    if name not in dir(owners[owner]):
                        message = (
                            f"uses {owner}.{name}, which Werkzeug does not have: a value of your own goes in "
                            "an extra from app_map()"
                        )
                        yield warning("attribute", path, message, used.lineno)
                    elif reason := misuse_of(used, node, owners[owner]):
                        # a method is true, and Werkzeug makes a body of what it can
                        is_quiet = isinstance(node, (ast.Expr, ast.If, ast.UnaryOp)) or name == "data"
                        message = f"misuses {owner}.{name}: {reason}"
                        yield raises("misuse", path, message, used, not is_quiet)


def misuse_of(used, node, passed):
    """Return what is wrong in what a node does with an attribute of the request or the response, or None."""
    member = getattr(type(passed), used.attr, None)
    match node:
        case ast.Call(func=func, args=args, keywords=keywords) if func is used:
            if callable(member):
                return misfit(inspect.signature(getattr(passed, used.attr)).bind, args, keywords)
            return "it is a value, and not a method to call"
        case ast.Attribute() | ast.Subscript() | ast.Expr() | ast.If() | ast.UnaryOp() if (
            inspect.isroutine(member)
        ):
            return "it is a method, and is not called"
        case ast.Assign(value=ast.Tuple() | ast.List() | ast.Dict() | ast.Set() as value):
            if used.attr in ("data", "status_code"):
                return f"it cannot be a {type(value).__name__.lower()}"
    if isinstance(used.ctx, ast.Store) and isinstance(member, property) and member.fset is None:
        return "it can only be read"
    return None


def client_findings(path, function, placeholders):
    """Yield a finding where main() takes text of the client for a number, or puts it where it can do harm.

    A name holds such text from where it is set to it, until it is set to something else or is looked for with
    in. A function that tests a str in some other way is left alone, and so is what comes after a test of what
    has no name, as request.args["sort"].
    """
    if TESTS & names_in(function):
        return
    tried = nodes_tried(function, {"ValueError", "Exception", "BaseException"})
    # the value of a placeholder is one name of a path, which leads to no other directory
    sent, sent_as_path, sent_as_text = set(placeholders), set(), set(placeholders)
    # reversed, the nodes are in the order of the source, and the parts of each come before it
    for node in reversed(list(own_nodes(function))):
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                for names, holders in ((sent, None), (sent_as_path, None), (sent_as_text, HOLDERS)):
                    is_sent = from_request(value, True, names, holders)
                    change = names.add if is_sent else names.discard
                    change(name)
            case ast.Compare(left=left, ops=[ast.In() | ast.NotIn()]):
                if from_request(left, holders=HOLDERS):
                    return
                for names in (sent, sent_as_path, sent_as_text):
                    names.difference_update(names_in(node))
            case ast.Call(func=ast.Name(id="int" | "float"), args=[value, *_]) if node not in tried:
                if from_request(value, names=sent_as_text, holders=HOLDERS):
                    text = ast.unparse(value)
                    message = f"takes {text} for a number, and it can be any text: catch the ValueError"
                    yield warning("number", path, message, node.lineno)
        if harm := harm_of(node, sent, sent_as_path):
            yield warning("injection", path, f"puts what the client sends in {harm}", node.lineno)


def harm_of(node, sent, sent_as_path):
    """Return what a node makes with text of the client that the client can do harm with, or None."""
    match node:
        case ast.JoinedStr() | ast.BinOp() | ast.Call(func=ast.Attribute(attr="format")):
            if from_request(node, True, sent) and SQL.match(text_of(node)):
                return "an SQL statement, which it can change: pass it as a parameter of the statement"
        case ast.Call(func=ast.Name(id="open" | "send_file"), args=[value, *_]):
            if from_request(value, True, sent_as_path):
                return FILE
        # an upload, and not something else with a save()
        case ast.Call(func=ast.Attribute(value=upload, attr="save"), args=[value, *_]):
            if from_request(upload, names=sent_as_path) and from_request(value, True, sent_as_path):
                return FILE
        case ast.Call(func=ast.Name(id="eval" | "exec"), args=[value, *_]):
            if from_request(value, True, sent):
                return "code that it runs, which can do anything: read it with json or ast.literal_eval()"
        case ast.Call(args=[value, *_]) if is_shell(node) and from_request(value, True, sent):
            return "a shell command, which it can add to: give a list of arguments, and no shell"
    return None


def is_shell(call):
    """Return True if a call has a shell run its first argument."""
    # only shell=False has a value that is false
    asks = any(each.arg == "shell" and getattr(each.value, "value", True) for each in call.keywords)
    return asks or name_of(call) in ("system", "popen")


def from_request(node, anywhere=False, names=frozenset(), holders=None):
    """Return True if a value is what the request or one of the names has, or is a str that starts with it.

    With anywhere, a str with it in any place counts as well. With holders, only those parts of a request do.
    """
    todo = [node]
    while todo:
        match todo.pop():
            case ast.Name(id=name):
                if name == "request" or name in names:
                    return True
            case ast.Call(func=func, args=args, keywords=keywords):
                given = [*args, *(each.value for each in keywords)]
                # get("page", 1, int) gives a number
                if not {"int", "float"} & set(map(name_of, given)):
                    todo.append(func)
                    if anywhere and name_of(func) in ("format", "join"):
                        todo += given
            case ast.Attribute(value=ast.Name(id="request"), attr=name) if holders and name not in holders:
                pass
            case ast.Attribute(value=inner) | ast.Subscript(value=inner):
                todo.append(inner)
            case ast.BinOp(left=left, right=right):
                todo += [left, right] if anywhere else [left]
            case ast.Tuple(elts=parts) | ast.List(elts=parts) if anywhere:
                todo += parts
            case ast.BoolOp(values=[first, *_]):
                todo.append(first)
            case ast.JoinedStr(values=parts):
                formatted = parts if anywhere else parts[:1]
                todo += [each.value for each in formatted if isinstance(each, ast.FormattedValue)]
    return False


def text_of(node):
    """Return what each str in an expression has, in the order of the source."""
    parts = [
        each for each in ast.walk(node) if isinstance(each, ast.Constant) and isinstance(each.value, str)
    ]
    return "".join(each.value for each in sorted(parts, key=lambda each: (each.lineno, each.col_offset)))


def remainder_findings(path, function):
    """Yield a finding where main() uses the remainder as a str: it is the list of the names that are left."""
    if Counter(names_bound(function))["remainder"] > 1:
        return
    for node in own_nodes(function):
        match node:
            case ast.Attribute(attr=attr) if attr in dir(list):
                continue
            case (
                ast.Attribute(value=ast.Name(id="remainder"))
                | ast.Compare(left=ast.Name(id="remainder"), comparators=[ast.Constant(value=str())])
                | ast.FormattedValue(value=ast.Name(id="remainder"), conversion=-1)
            ):
                message = "uses remainder as a str, and it is a list: join it first"
                yield raises("remainder", path, message, node, isinstance(node, ast.Attribute))


def shared_findings(path, tree):
    """Yield a finding for what a script makes once and gives every request as an extra, where each needs its own."""
    dicts = [node for node in ast.walk(tree) if isinstance(node, ast.Dict)]
    given = {value.id for node in dicts for value in node.values if isinstance(value, ast.Name)}
    # app_map() can make its own by that name
    given -= set(repeated(names_bound(tree)))
    # what the script itself sets in one is meant for every request
    for node in own_nodes(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store):
            given.discard(name_of(node.value))
    for node in tree.body:
        match node:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call() as call) if name in given:
                made = ast.unparse(call)
                if made.endswith("SimpleNamespace()"):
                    reason = "what is set for one is there for the next"
                elif made.startswith("sqlite3.connect(") and "check_same_thread" not in made:
                    reason = "it works in no thread but the one that made it"
                else:
                    continue
                message = f"gives every request the same {name}, and {reason}: make it in app_map()"
                yield warning("shared", path, message, node.lineno)


def module_findings(path, tree, imports, own):
    """Yield a finding for each name that a file asks a module for, and that it does not have.

    The modules are those of the app and MODULES.

    One that a file sets, as store.db = connect(), is there for that file and for those read after it: the
    script is read first. One that the file is ready to do without is left out: it is in a try for that, or in
    an if that asks for the version of Python, or hasattr() is asked.
    """
    spared = {"*", *names_tried(tree, {"ImportError", "AttributeError"})}
    tried = nodes_tried(tree, {"ModuleNotFoundError", "Exception", "BaseException"})
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Name(id="hasattr"), args=[_, ast.Constant(value=name)]):
                spared.add(name)
            case ast.Attribute(ctx=ast.Store()) if whole := whole_name(node, imports):
                own[whole] = StandIn()
            case ast.If(test=test) if {"version_info", "TYPE_CHECKING"} & names_in(test):
                spared.update(map(name_of, ast.walk(node)))
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=aliases) if node not in tried:
                asked = [alias.name for alias in aliases]
            case ast.ImportFrom(module=module, level=0, names=aliases) if node not in tried:
                asked = [f"{module}.{alias.name}" for alias in aliases]
            case ast.Attribute():
                asked = [whole_name(node, imports)]
            case _:
                continue
        for whole in asked:
            owner, _, name = whole.rpartition(".")
            thing = None if own[whole] else stands_for(owner, own)
            if thing is not None and name not in spared and not has(thing, name):
                where = f"Python {PYTHON} does not have" if owner in MODULES else "is not there"
                message = f"asks for {whole}, which {where}: a 500 where it runs"
                yield raises("attribute", path, message, node)


def waiting_findings(path, tree, imports):
    """Yield a finding for each call that can hold a request up without end."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        called, named = whole_name(node.func, imports), {each.arg for each in node.keywords}
        if called == "pdb.set_trace" or getattr(node.func, "id", None) == "breakpoint":
            message = "stops the request until someone answers at the terminal of the server"
            yield warning("debugger", path, message, node.lineno)
        # the third argument of urlopen() is its timeout, and what ** holds is not known
        elif called in CLIENTS and not node.args[2:] and not {"timeout", None} & named:
            message = f"calls {called}() with no timeout, and waits for as long as the other server takes"
            yield warning("timeout", path, message, node.lineno)


def finally_findings(path, tree):
    """Yield a finding for each return in a finally, which is the answer whatever its try raises."""
    ends = [each for node in ast.walk(tree) if isinstance(node, TRIES) for each in node.finalbody]
    for node in dict.fromkeys(own_nodes(ast.Module(ends, []))):
        if isinstance(node, ast.Return):
            message = "returns in a finally, and so drops an abort() or an error of its try"
            yield warning("abort-caught", path, message, node.lineno)


def abort_caught_findings(path, tree):
    """Yield a finding for each except that takes what an abort() in its try raises, along with every error.

    One that raises it again is left out, and so is a try with an except for a class of HTTP_ERRORS, or one
    that asks for HTTPException: that one means to take it. The try inside another comes first, and what is
    taken there does not get to the other.
    """
    if has_own_abort(tree):
        return
    taken = set()
    for node in reversed(list(ast.walk(tree))):
        if not isinstance(node, TRIES):
            continue
        aborts = {each: each.lineno for each in own_nodes(node) if is_abort(each) and each not in taken}
        for handler in node.handlers if aborts else ():
            named = names_in(handler.type) if handler.type else {"BaseException"}
            is_meant = HTTP_ERRORS & named or "HTTPException" in names_in(handler)
            if not is_meant and not {"Exception", "BaseException"} & named:
                continue
            if not any(raises_again(each, handler.name) for each in own_nodes(handler)):
                taken.update(aborts)
                if not is_meant:
                    message = (
                        f"takes what the abort() on line {min(aborts.values())} raises, so its status is not the "
                        "answer: name the errors that are expected, or call abort() after the try"
                    )
                    yield warning("abort-caught", path, message, handler.lineno)
            break


def misuse_findings(path, tree, imports, own):
    """Yield a finding for each call that a function cannot take, and each function that is tested, not called.

    The functions are those of the file itself, of the modules of the app and, for a call, of MODULES.
    """
    defs = defs_of(tree)

    def thing_at(node):
        name = getattr(node, "id", None)
        return defs[name] if name in defs else stands_for(whole_name(node, imports), own)

    for node in ast.walk(tree):
        match node:
            case ast.Call(func=func, args=args, keywords=keywords) if takes := taken_by(thing_at(func)):
                if reason := misfit(takes.bind, args, keywords):
                    yield raises("misuse", path, f"misuses {name_of(func)}(): {reason}", node)
            case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test):
                for each in test.values if isinstance(test, ast.BoolOp) else [test]:
                    # what a not is before, or the test itself
                    tested = getattr(each, "operand", each)
                    thing = thing_at(tested)
                    if isinstance(thing, StandIn) and taken_by(thing):
                        message = (
                            f"tests {name_of(tested)}, which is a function and so is always true: call it"
                        )
                        yield warning("misuse", path, message, node.lineno)


def value_findings(path, tree):
    """Yield a finding for each value that does not go with another, or is not what it is taken for."""
    own = set(names_bound(tree))
    for node in ast.walk(tree):
        message, is_sure = None, True
        match node:
            case (
                ast.BinOp(left=left, op=ast.Add(), right=right)
                | ast.Compare(
                    left=left, ops=[ast.Lt() | ast.LtE() | ast.Gt() | ast.GtE()], comparators=[right]
                )
            ):
                # what comes right before the last + of a longer sum
                while isinstance(left, ast.BinOp) and isinstance(left.op, ast.Add):
                    left = left.right
                if {gives(left, own), gives(right, own)} == {"str", "number"}:
                    message = "puts a str and a number together: make them alike with str() or int()"
                    # with nothing sent, get() gives its default, which may go with the other
                    is_sure = "get" not in (name_of(left), name_of(right))
            case ast.Call(
                func=ast.Attribute(value=ast.Constant(value=str() as text), attr="format"),
                args=args,
                keywords=keywords,
            ) if reason := misfit(text.format, args, keywords):
                message = f"gives a text values that do not fit it: {reason}"
            case ast.BinOp(
                left=ast.Constant(value=str() as text), op=ast.Mod(), right=ast.Tuple(elts=args)
            ) if reason := misfit(lambda *values, text=text: text % values, args, []):
                message = f"gives a text values that do not fit it: {reason}"
            case ast.Assign(
                value=ast.Call(func=ast.Attribute(attr="sort"), args=[], keywords=keywords)
            ) if {each.arg for each in keywords} <= {"key", "reverse"}:
                message, is_sure = "takes what sort() gives, which is None: use sorted()", False
        if message:
            yield raises("misuse", path, message, node, is_sure)


def gives(node, own):
    """Return "str" or "number" where an expression is sure to give one, or None.

    own is the names that the file defines, as one of Python's functions can be there in another form.
    """
    match node:
        case ast.JoinedStr() | ast.Constant(value=str()):
            return "str"
        case ast.Constant(value=int() | float()):
            return "number"
        case ast.Call(func=ast.Name(id=name)) if name not in own:
            return RESULTS.get(name)
        # with a third argument, get() gives what that makes of the str
        case (
            ast.Subscript(value=ast.Attribute(value=ast.Name(id="request"), attr=holder))
            | ast.Call(
                func=ast.Attribute(
                    value=ast.Attribute(value=ast.Name(id="request"), attr=holder), attr="get"
                ),
                args=[_] | [_, _],
                keywords=[],
            )
        ) if holder in HOLDERS:
            return "str"
    return None


def taken_by(thing):
    """Return the inspect.Signature of what is called, or None where it is not known."""
    try:
        return inspect.signature(thing)
    # it is no function, or is written in C and does not say
    except (TypeError, ValueError):
        return None


def signature_of(function):
    """Return the inspect.Signature of a def, as its source has it."""
    args, kinds = function.args, inspect.Parameter
    in_place = [*args.posonlyargs, *args.args]
    defaults = dict(zip(reversed(in_place), reversed(args.defaults)))
    defaults |= {arg: default for arg, default in zip(args.kwonlyargs, args.kw_defaults) if default}
    of_kind = (
        (kinds.POSITIONAL_ONLY, args.posonlyargs),
        (kinds.POSITIONAL_OR_KEYWORD, args.args),
        (kinds.VAR_POSITIONAL, [args.vararg]),
        (kinds.KEYWORD_ONLY, args.kwonlyargs),
        (kinds.VAR_KEYWORD, [args.kwarg]),
    )
    return inspect.Signature(
        [
            inspect.Parameter(arg.arg, kind, default=defaults.get(arg, kinds.empty))
            for kind, group in of_kind
            for arg in group
            if arg
        ]
    )


class StandIn(int):
    """What stands for a value that is not known: a number that has every name and item, and takes a call.

    It is written as nothing. One that stands for a def is given its signature, as __signature__.
    """

    def __getattr__(self, name):
        return StandIn()

    __getitem__ = __call__ = __getattr__

    def __bool__(self):
        return True

    def __format__(self, spec):
        return ""


def misfit(function, args, keywords):
    """Return why a function cannot take the arguments of a call, in the words of Python, or None.

    The function is tried, and so it is one of Python, as Signature.bind() is: never one of the app.
    """
    named = {each.arg: StandIn() for each in keywords}
    # what *args and **kwargs hold is not known
    if None in named or any(isinstance(each, ast.Starred) for each in args):
        return None
    try:
        function(*(StandIn() for _ in args), **named)
    except (LookupError, TypeError, ValueError) as reason:
        return str(reason)
    return None


def no_effect_findings(path, tree):
    """Yield a finding for each test and error that nothing is done with, and each def that another replaces."""
    for node in ast.walk(tree):
        match node:
            case ast.Expr(value=ast.Compare()):
                yield warning("no-effect", path, "compares, and does nothing with the answer", node.lineno)
            case ast.Expr(value=ast.Call() as made) if name_of(made) in ERRORS:
                message = f"makes a {name_of(made)}, and does not raise it"
                yield warning("no-effect", path, message, node.lineno)
            case ast.Module(body=body) | ast.ClassDef(body=body):
                defs = [each for each in body if isinstance(each, FUNCTIONS) and not each.decorator_list]
                last = {each.name: each for each in defs}
                for each in defs:
                    if last[each.name] is not each:
                        message = (
                            f"defines {each.name}(), and line {last[each.name].lineno} defines it again"
                        )
                        yield warning("no-effect", path, message, each.lineno)


def condition_findings(path, tree):
    """Yield a finding for each test and key that is there twice, and each test that can only go one way."""
    above = {}
    for node in ast.walk(tree):
        match node:
            # an elif is an if that is all of the else of another, which comes before it here
            case ast.If(test=test, orelse=[ast.If() as following]):
                tests = above[following] = above.get(node, frozenset()) | {ast.unparse(test)}
                asked = ast.unparse(following.test)
                if asked in tests:
                    message = f"asks {asked} again, which an if above it has taken"
                    yield warning("condition", path, message, following.lineno)
            case ast.Dict(keys=keys):
                for key in repeated(each.value for each in keys if isinstance(each, ast.Constant)):
                    message = f"has the key {key!r} twice, and only the last one counts"
                    yield warning("condition", path, message, node.lineno)
            case ast.Compare(
                ops=[ast.Is() | ast.IsNot()],
                comparators=[ast.Constant(value=str() | int() | float() as value)],
            ) if not isinstance(value, bool):
                message = f"asks if it is the very object {value!r}, and an equal one is not: use == or !="
                yield warning("condition", path, message, node.lineno)
            # a value is never two things at once, and so it is always unlike one of them
            case ast.BoolOp(op=op, values=values):
                answer, unlike = ("true", ast.NotEq) if isinstance(op, ast.Or) else ("false", ast.Eq)
                compared = {
                    (ast.unparse(each.left), each.comparators[0].value)
                    for each in values
                    if isinstance(each, ast.Compare)
                    and [type(op) for op in each.ops] == [unlike]
                    and isinstance(each.comparators[0], ast.Constant)
                }
                for name in repeated(name for name, _ in compared):
                    yield warning(
                        "condition", path, f"is always {answer}, whatever {name} is", node.lineno
                    )


def repeated(items):
    """Return each of some items that is there more than once."""
    return [item for item, times in Counter(items).items() if times > 1]


def raises_again(node, name):
    """Return True if a node raises the exception that an except took under a name."""
    match node:
        case ast.Raise(exc=None):
            return True
        case ast.Raise(exc=ast.Name(id=raised)):
            return raised == name
    return False


# How a function reads


def complexity_of(function):
    """Return the McCabe complexity of a function: one, and one more for each if, loop, except and case.

    A last case that takes whatever is left is as an else, and is not counted. A def inside the function has
    a complexity of its own.
    """
    own = list(own_nodes(function))
    cases = sum(
        not matches_all(case) for node in own if isinstance(node, ast.Match) for case in node.cases
    )
    return 1 + sum(isinstance(node, BRANCHES) for node in own) + cases


# What a file imports


def imports_of(tree):
    """Return what each name that a file imports stands for, as {"when": "datetime.date"}.

    A name that the file gives another value as well may be anything, and is left out.
    """
    pairs = []
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=aliases):
                for each in aliases:
                    # import os.path gives the file the name os
                    first = each.name.partition(".")[0]
                    pairs.append((each.asname, each.name) if each.asname else (first, first))
            case ast.ImportFrom(module=module, level=0, names=aliases):
                pairs += [(each.asname or each.name, f"{module}.{each.name}") for each in aliases]
    times = Counter(names_bound(tree))
    return {name: whole for name, whole in pairs if times[name] == pairs.count((name, whole))}


def whole_name(node, imports):
    """Return the name of an expression in full, as "os.path.join" for join, or "" if it is not of an import."""
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    first = imports.get(getattr(node, "id", None))
    return ".".join([first, *reversed(names)]) if first else ""


def stands_for(whole, own):
    """Return what a name in full leads to in a module of the app or in one of MODULES, or None."""
    names = whole.split(".")
    for end in range(len(names), 0, -1):
        module = ".".join(names[:end])
        thing = own[module]
        if not thing and module in MODULES:
            # Python can be built without one, such as sqlite3
            with contextlib.suppress(ImportError):
                thing = importlib.import_module(module)
        if thing:
            for name in names[end:]:
                # a number has names of its own, and what this one stands for may not be a number
                thing = StandIn() if isinstance(thing, StandIn) else getattr(thing, name, None)
            return thing
    return None


def defs_of(tree):
    """Return {name: StandIn} for each def at the top of a file that nothing else there has the name of."""
    times, defs = Counter(names_bound(tree)), {}
    for node in tree.body:
        if isinstance(node, FUNCTIONS) and not node.decorator_list and times[node.name] == 1:
            defs[node.name] = StandIn()
            defs[node.name].__signature__ = signature_of(node)
    return defs


class Modules(dict):
    """The modules of an app, as {name: what module_of() makes of it}, each read when it is first asked for.

    It is None for a module that is installed, there or anywhere else, and for a name that no file has. read is
    read_source() of cylinder_cli.py, and sources is the path and the Source of each module so far.
    """

    def __init__(self, directory, read):
        super().__init__({"": None})
        self.directory, self.read, self.sources = directory, read, []
        # pip lists what it puts in a directory
        for record in pathlib.Path(directory).glob("*.dist-info/RECORD"):
            for file in re.findall(r"^([\w/]+)\.py,", record.read_text("utf-8"), re.MULTILINE):
                self[file.removesuffix("/__init__").replace("/", ".")] = None

    def __missing__(self, name):
        self[name], names = None, name.split(".")
        beneath = os.path.join(self.directory, *names).replace(os.sep, "/")
        folder = os.path.dirname(beneath) or os.curdir
        # windows and macos find a file by its name in other capitals too, and an import does not
        entries = os.listdir(folder) if os.path.isdir(folder) else ()
        # a directory in a package needs no __init__.py, and nothing says then which names it has
        if names[1:] and names[-1] in entries and os.path.isdir(beneath):
            self[name] = StandIn()
        # a package comes before a file of the same name, as it does for Python
        for path, entry, package in (
            (f"{beneath}/__init__.py", names[-1], names),
            (f"{beneath}.py", f"{names[-1]}.py", names[:-1]),
        ):
            if entry in entries and os.path.isfile(path):
                source = self.read(path)
                self.sources.append((path, source))
                # one that does not compile may have any name
                self[name] = StandIn()
                if source.tree:
                    write_out_imports(source.tree, package)
                    self[name] = module_of(name, source.tree)
                break
        return self[name]


def module_of(name, tree):
    """Return a module that has the names which a file gives its own, with a StandIn for the value of each.

    It is a StandIn itself where the source does not tell every name.
    """
    module, names = types.ModuleType(name), ["__file__"]
    for node in tree.body:
        # what a def or a class has inside is not a name of the module
        names += [node.name] if isinstance(node, (*FUNCTIONS, ast.ClassDef)) else names_bound(node)
    for node in ast.walk(tree):
        names += node.names if isinstance(node, ast.Global) else ()
    if "*" in names or defines_unseen(tree):
        return StandIn()
    vars(module).update(dict.fromkeys(names, StandIn()) | defs_of(tree))
    return module


def write_out_imports(tree, package):
    """Give each import of a module that starts with a dot the whole name of what it is from.

    package is the names that lead to the package which the module is in, as ["shop", "web"].
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            above = package[: len(package) + 1 - node.level]
            node.module, node.level = ".".join(filter(None, [*above, node.module])), 0


def has(thing, name):
    """Return True if something has a name, or is a package with a module of that name.

    To find one, find_spec() runs the package: only one of Python, which has a __spec__, is asked for.
    """
    is_package = hasattr(thing, "__path__") and thing.__spec__
    return hasattr(thing, name) or bool(
        is_package and importlib.util.find_spec(f"{thing.__name__}.{name}")
    )


# What a node of a syntax tree is


def own_nodes(function):
    """Yield the nodes in the body of a def that are its own, and not those of a def, a lambda or a class in it.

    Anything else with a body, such as a try, has its nodes yielded in the same way.
    """
    todo = list(function.body)
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, (*FUNCTIONS, ast.Lambda, ast.ClassDef)):
            todo.extend(ast.iter_child_nodes(node))


def name_of(node):
    """Return the name that an expression ends in, as "get" for request.args.get, or None.

    A call is named for what it calls, and a part of an import for what it imports.
    """
    match node:
        case ast.Call(func=func):
            return name_of(func)
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name):
            return name
    return None


def is_abort(node):
    """Return True if a node is a call of the abort() that Cylinder passes a handler."""
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "abort"


def matches_all(case):
    """Return True if a case of a match takes whatever is matched: case _, or a name with no guard."""
    return case.guard is None and isinstance(case.pattern, ast.MatchAs) and case.pattern.pattern is None

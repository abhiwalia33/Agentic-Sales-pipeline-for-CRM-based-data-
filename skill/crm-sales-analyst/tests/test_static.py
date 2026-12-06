"""Stage 5b: static safety checks on every script.

No script may import or call network, subprocess, eval/exec or dynamic
import machinery. Imports are limited to the standard-library modules
listed below, pandas, and the skill's own modules. Checked with the AST
(robust to formatting) and with a plain-text scan (catches strings too).
"""

import ast
import os
import re

import pytest

from conftest import SCRIPTS

SCRIPT_FILES = sorted(f for f in os.listdir(SCRIPTS) if f.endswith(".py"))

ALLOWED_IMPORTS = {
    "argparse", "csv", "hashlib", "json", "math", "os", "random", "re", "sqlite3", "statistics",
    "sys", "time", "collections", "datetime", "decimal", "pandas",
    "_common", "query", "kpis",  # the skill's own modules
}
BANNED_MODULES = {"socket", "urllib", "requests", "http", "httpx", "aiohttp", "ftplib", "smtplib",
                  "telnetlib", "subprocess", "multiprocessing", "asyncio", "ctypes", "importlib",
                  "pickle", "shelve", "base64", "webbrowser", "xmlrpc", "ssl", "urllib3"}
BANNED_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
BANNED_ATTRS = {("os", "system"), ("os", "popen"), ("os", "startfile"), ("os", "fork"),
                ("os", "execv"), ("os", "execve"), ("os", "execl"), ("os", "spawnl"), ("os", "spawnv"),
                ("os", "posix_spawn"), ("sqlite3", "enable_load_extension")}
# The prompt's self-scan pattern, plus enabling extension loading. Plain
# mentions of load_extension (query.py's deny-list and docstring) are fine;
# the AST test forbids any call to it.
TEXT_PATTERN = re.compile(r"subprocess|os\.system|eval\(|exec\(|requests|urllib|socket|base64|"
                          r"enable_load_extension")


def test_scripts_found():
    assert set(SCRIPT_FILES) >= {"profile_csv.py", "build_warehouse.py", "query.py", "kpis.py",
                                 "verify.py", "demo_data.py", "_common.py"}


@pytest.mark.parametrize("name", SCRIPT_FILES)
def test_ast_no_network_subprocess_eval(name):
    src = open(os.path.join(SCRIPTS, name), encoding="utf-8").read()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                assert top not in BANNED_MODULES, f"{name}: import {a.name}"
                assert top in ALLOWED_IMPORTS, f"{name}: unexpected import {a.name}"
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            assert top not in BANNED_MODULES, f"{name}: from {node.module} import"
            assert top in ALLOWED_IMPORTS, f"{name}: unexpected import from {node.module}"
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name):
                assert f.id not in BANNED_CALLS, f"{name}: call {f.id}()"
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                assert (f.value.id, f.attr) not in BANNED_ATTRS, f"{name}: {f.value.id}.{f.attr}()"
                assert f.attr not in ("enable_load_extension", "load_extension"), name


@pytest.mark.parametrize("name", SCRIPT_FILES)
def test_text_scan(name):
    """Equivalent of the prompt's self-scan grep (subprocess, os.system, eval(,
    exec(, requests, urllib, socket, base64) on each script: no hits at all."""
    hits = [f"{name}:{i}: {line.strip()}"
            for i, line in enumerate(open(os.path.join(SCRIPTS, name), encoding="utf-8"), 1)
            if TEXT_PATTERN.search(line)]
    assert hits == []


def test_inputs_must_be_local_files():
    """pandas.read_csv would accept a URL; verify.py checks os.path.isfile first."""
    src = open(os.path.join(SCRIPTS, "verify.py"), encoding="utf-8").read()
    assert "os.path.isfile(a.input)" in src

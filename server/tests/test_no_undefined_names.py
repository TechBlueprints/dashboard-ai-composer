"""Every name a server module uses is one it defines, imports or Python has.

A name used inside a function and defined nowhere fails only when that
function runs, and a feed's fetch runs only on a live server: the layout
feed lost its viewport table this way once, with every other test passing.
"""

import builtins
import os
import symtable

import pytest

SERVER = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

def _modules():
    for folder, dirs, files in os.walk(SERVER):
        dirs[:] = [d for d in dirs if d not in (".venv", "__pycache__", "tests")]
        for name in sorted(files):
            if name.endswith(".py"):
                yield os.path.relpath(os.path.join(folder, name), SERVER)


def undefined_names(source, path="<module>"):
    """The names a module's code looks up in the module and would not find."""
    top = symtable.symtable(source, path, "exec")
    defined = {s.get_name() for s in top.get_symbols()
               if s.is_assigned() or s.is_imported() or s.is_namespace() or s.is_parameter()}
    # a function that says "global x" and assigns it defines x for the module
    def gather(table):
        for s in table.get_symbols():
            if s.is_declared_global() and s.is_assigned():
                defined.add(s.get_name())
        for child in table.get_children():
            gather(child)
    gather(top)
    known = defined | set(dir(builtins))
    missing = set()

    def walk(table):
        for s in table.get_symbols():
            name = s.get_name()
            # Looked up in the module: at the top, any name used; inside a
            # function or class, a name Python resolves as a global
            in_module = table is top or s.is_global()
            dunder = name.startswith("__") and name.endswith("__")  # Python's own
            if in_module and s.is_referenced() and name not in known and not dunder:
                missing.add(name)
        for child in table.get_children():
            walk(child)
    walk(top)
    return sorted(missing)


def test_the_check_sees_a_lost_name():
    lost = "def fetch():\n    return _TABLE.get('a')\n"
    assert undefined_names(lost) == ["_TABLE"]
    assert undefined_names("_TABLE = {}\n" + lost) == []
    assert undefined_names("import os\ndef f(x):\n    y = x\n    return os.sep, y, len(x)\n") == []
    assert undefined_names("def f():\n    global N\n    N = 1\ndef g():\n    return N\n") == []


@pytest.mark.parametrize("path", list(_modules()))
def test_a_module_uses_no_name_it_lacks(path):
    with open(os.path.join(SERVER, path)) as f:
        assert undefined_names(f.read(), path) == []

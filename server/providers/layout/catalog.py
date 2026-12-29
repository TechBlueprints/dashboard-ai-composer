"""The pane catalogue: this tree's panes, and the panes a deployment brings.
The same files list the looks (below, "Looks").

This tree's panes are in ``frontend/src/panes/catalog.json``. A deployment adds
its own as ``frontend/src/deployment/<name>.catalog.json`` (same shape, a
``"panes"`` list), beside the ``<name>.panes.tsx`` that draws them
(frontend/src/deployment/README.md). A deployment's entry is refused when it

- has the name of a pane this tree already has, or of one read before it, or
- does not say whether it needs a model (``"inference": {"level", "why"}``,
  providers/inference.py).

On a box there is one file, ``/etc/dashboard/panes.json``, already merged:
``deploy.sh`` writes it from ``python3 server/providers/layout/catalog.py``,
which prints the merged catalogue and stops with an error when an entry is
refused; a deployment outside this tree names its folder of catalogue files
on that command line. An entry may say ``"after": "<pane>"`` to stand behind
that pane instead of at the end. So this file runs alone too, on the Python of the machine that
deploys, with nothing imported from the rest of the tree but inference.py.

Looks. A look is a whole-screen design that draws a layout state in place of
its packed slots (``"screen": "<look>"``). The catalogue's ``"looks"`` list
names each one: ``name`` (lower-case letters and digits, since a layout's
theme keys are made from it), ``title``, ``description``, ``themes`` (its
colour themes, its own first), ``settings`` (``{"Map": [...]}`` allows
``theme.<name>Map``) and the same ``inference`` label a pane carries. A
deployment adds its own in its ``<name>.catalog.json`` files, beside a
``<name>.looks.tsx`` that draws them. The layout check
(schema.py) and the MCP server's colours tool read the looks from here.
"""

import glob
import json
import os
import re
import sys

try:
    from ..inference import fault as _inference_fault
except ImportError:  # run as a script, by deploy.sh
    import importlib.util

    _spec = importlib.util.spec_from_file_location(
        "_inference", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "..", "inference.py"))
    _module = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_module)
    _inference_fault = _module.fault

_HERE = os.path.dirname(os.path.abspath(__file__))
_FRONTEND_SRC = os.path.abspath(os.path.join(_HERE, "..", "..", "..", "frontend", "src"))

#: This tree's own panes
REPO_CATALOG_PATH = os.path.join(_FRONTEND_SRC, "panes", "catalog.json")
#: Where a deployment's catalogue files are, in the repository
DEPLOYMENT_GLOB = os.path.join(_FRONTEND_SRC, "deployment", "*.catalog.json")
#: The merged catalogue on a box
DEFAULT_CATALOG_PATH = "/etc/dashboard/panes.json"


def _read(path):
    with open(path) as f:
        return json.load(f).get("panes", [])


def _read_looks(path):
    """The file's looks, or None when it says nothing of looks."""
    with open(path) as f:
        return json.load(f).get("looks")


_LOOK_NAME = re.compile(r"^[a-z][a-z0-9]*$")
#: Theme keys that are the layout's own, so no look may be named after them
_TAKEN_THEME_KEYS = {"look", "nightmode"}


def look_fault(entry):
    """What is wrong with a look's catalogue entry, or None."""
    if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
        return "an entry has no name"
    name = entry["name"]
    if not _LOOK_NAME.match(name) or name.lower() in _TAKEN_THEME_KEYS:
        return f"look {name!r}: the name must be lower-case letters and digits"
    themes = entry.get("themes")
    if (not isinstance(themes, list) or not themes
            or not all(isinstance(t, str) and t for t in themes)):
        return f"look {name!r}: it must list its themes, its own first"
    settings = entry.get("settings", {})
    if not isinstance(settings, dict) or not all(
            isinstance(k, str) and k[:1].isupper() and k != "Until"
            and isinstance(v, list) and v for k, v in settings.items()):
        return (f"look {name!r}: settings must be {{\"Key\": [allowed values]}}, "
                "each key starting with a capital")
    label = entry.get("inference")
    problem = (_inference_fault(label.get("level"), label.get("why"))
               if isinstance(label, dict) else "inference label missing")
    return f"look {name!r}: {problem}" if problem else None


def merge_looks(own, brought):
    """(looks, refusals), as ``merge`` does for panes. A faulty entry of this
    tree's own is refused too."""
    looks, names, refusals = [], set(), []
    for source, entries in [("catalog.json", own)] + list(brought):
        for entry in entries or []:
            problem = look_fault(entry)
            if not problem and entry["name"] in names:
                problem = f"look {entry['name']!r} is already in the catalogue"
            if problem:
                refusals.append(f"{source}: {problem}")
                continue
            names.add(entry["name"])
            looks.append(entry)
    return looks, refusals


def merge(own, brought):
    """(panes, refusals). ``own`` is this tree's entries; ``brought`` is a list
    of (file name, entries) in the order read. Refusals are sentences."""
    panes = list(own)
    names = {p.get("name") for p in panes}
    refusals = []
    for source, entries in brought:
        for entry in entries:
            name = entry.get("name") if isinstance(entry, dict) else None
            if not name:
                refusals.append(f"{source}: an entry has no name")
                continue
            if name in names:
                refusals.append(f"{source}: pane {name!r} is already in the catalogue")
                continue
            label = entry.get("inference")
            problem = (_inference_fault(label.get("level"), label.get("why"))
                       if isinstance(label, dict) else "inference label missing")
            if problem:
                refusals.append(f"{source}: pane {name!r}: {problem}")
                continue
            names.add(name)
            # "after": the pane it stands behind in the catalogue (the order
            # is part of what a layout is keyed to); without it, at the end
            entry = dict(entry)
            after = entry.pop("after", None)
            at = next((i + 1 for i, p in enumerate(panes) if p.get("name") == after), len(panes))
            panes.insert(at, entry)
    return panes, refusals


def _deployment_files(folders=()):
    paths = glob.glob(DEPLOYMENT_GLOB)
    for folder in folders:
        paths += glob.glob(os.path.join(folder, "*.catalog.json"))
    return sorted(paths, key=os.path.basename)


def load_repo(folders=()):
    """(panes, refusals) from the repository: this tree's catalogue and every
    deployment catalogue file, in name order. ``folders`` are a deployment's
    own, outside this tree."""
    brought = []
    refusals = []
    for path in _deployment_files(folders):
        try:
            brought.append((os.path.basename(path), _read(path)))
        except (OSError, ValueError, AttributeError) as e:
            refusals.append(f"{os.path.basename(path)}: unreadable: {e}")
    panes, more = merge(_read(REPO_CATALOG_PATH), brought)
    return panes, refusals + more


def load_repo_looks(folders=()):
    """(looks, refusals) from the repository, as ``load_repo`` for panes."""
    brought = []
    refusals = []
    for path in _deployment_files(folders):
        try:
            brought.append((os.path.basename(path), _read_looks(path) or []))
        except (OSError, ValueError, AttributeError) as e:
            refusals.append(f"{os.path.basename(path)}: unreadable: {e}")
    looks, more = merge_looks(_read_looks(REPO_CATALOG_PATH) or [], brought)
    return looks, refusals + more


def load(path="", log=None):
    """The catalogue's entries. ``path`` (``[layout] pane_catalog``) or the
    box's merged file is read as it is; without either, the repository's is
    merged here. Raises OSError or ValueError when the file cannot be read."""
    if not path and os.path.exists(DEFAULT_CATALOG_PATH):
        path = DEFAULT_CATALOG_PATH
    if path:
        return _read(path)
    panes, refusals = load_repo()
    for refusal in refusals:
        if log:
            log(f"[layout] pane catalogue: {refusal}")
    return panes


def load_looks(path="", log=None):
    """The looks, as ``load`` gives the panes. None when the file that is read
    says nothing of looks (one written before there were any) or cannot be
    read: a layout's look is then not checked, rather than refused."""
    if not path and os.path.exists(DEFAULT_CATALOG_PATH):
        path = DEFAULT_CATALOG_PATH
    try:
        if path:
            return _read_looks(path)
        looks, refusals = load_repo_looks()
    except (OSError, ValueError, AttributeError) as e:
        if log:
            log(f"[layout] looks: unreadable: {e}")
        return None
    for refusal in refusals:
        if log:
            log(f"[layout] looks: {refusal}")
    return looks


def main():
    """python3 catalog.py [a deployment's folder of *.catalog.json files ...]"""
    folders = sys.argv[1:]
    panes, refusals = load_repo(folders)
    looks, more = load_repo_looks(folders)
    refusals = refusals + more
    if refusals:
        for refusal in refusals:
            sys.stderr.write(f"pane catalogue: {refusal}\n")
        return 1
    if not _deployment_files(folders):
        # Nothing brought: this tree's file, byte for byte
        with open(REPO_CATALOG_PATH) as f:
            sys.stdout.write(f.read())
        return 0
    with open(REPO_CATALOG_PATH) as f:
        comment = json.load(f).get("_comment", "")
    json.dump({"_comment": comment, "panes": panes, "looks": looks}, sys.stdout, indent=2,
              ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

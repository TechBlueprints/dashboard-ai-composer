"""The camera wall's page side (frontend/src/lib/cameraWall.ts): the names and
the grid, run as they are by node; and that both of its screens stand on it."""

import json
import os
import shutil
import subprocess

import pytest

SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "src"))
LIB = os.path.join(SRC, "lib", "cameraWall.ts")


def _run(expression):
    """The value of an expression over the module `wall`."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    major = int(subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip("v\n").split(".")[0])
    if major < 24:
        pytest.skip("this node does not read TypeScript by itself")
    script = ("globalThis.window = { location: { search: '', href: 'http://localhost/' } };"
              f"const wall = await import({json.dumps('file://' + LIB)});"
              f"console.log(JSON.stringify({expression}));")
    done = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout)


def test_a_cameras_name_is_said_without_the_word_camera():
    assert _run("['porch_camera_left', 'workshop', 'loading_dock'].map(wall.cameraTitle)") == [
        "Porch Left", "Workshop", "Loading Dock"]


def test_every_picture_fits_the_box_with_its_strip_and_its_gaps():
    w, h, gap, strip = 1108, 1337, 10.24, 40.96  # the rack display's, in the page's own px
    for n, grid in enumerate(_run(
            f"Array.from({{length: 16}}, (_, i) => wall.bestGrid(i + 1, {w}, {h}, {gap}, {strip}))"), start=1):
        assert grid["cols"] * grid["rows"] >= n
        assert grid["width"] > 0
        assert grid["cols"] * grid["width"] + (grid["cols"] - 1) * gap <= w + 0.01, n
        high = grid["width"] * 9 / 16 + strip
        assert grid["rows"] * high + (grid["rows"] - 1) * gap <= h + 0.01, n


def test_two_cameras_stand_one_over_the_other_on_a_five_by_four_display():
    assert _run("wall.bestGrid(2, 1108, 1337, 10.24, 40.96)")["cols"] == 1


def test_no_cameras_is_an_empty_grid_and_not_a_fault():
    assert _run("wall.bestGrid(0, 1108, 1337, 10.24, 40.96)")["cols"] == 1


def test_the_plain_pane_and_the_lcars_screen_share_the_workings():
    """One place says which cameras are up and how a player is made."""
    for path in (("panes", "CameraWallPane.tsx"), ("lcars", "LcarsCameraWall.tsx")):
        with open(os.path.join(SRC, *path)) as f:
            source = f.read()
        assert 'from "../lib/cameraWall"' in source, path
        assert "new WebSocket" not in source and "video-rtc" not in source, path

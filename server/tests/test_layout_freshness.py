"""A layout is kept until something changes it. A deploy that brings another
hand-written layout does, without anybody asking the server for it."""

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from providers.layout.base import LayoutProvider
from providers.layout.chain import LayoutProviderChain
from providers.layout.custom import CustomLayoutStore
from providers.layout.static import StaticLayoutProvider
from spool.feeds import FeedContext, _LayoutPolicy, _make_layout_fetch, respool_layout
from spool.store import SpoolStore

SETTINGS = {"dashboard.name": "home", "layout.form_factors": "landscape"}


def layout(pane="clock"):
    return {"schema": "layout/v2", "dashboard": "home", "formFactor": "landscape",
            "states": {"all": {"slots": [{"pane": pane}]}}}


class Settings:
    def __init__(self, **more):
        self._values = {**SETTINGS, **more}

    def get(self, key, default=None):
        return self._values.get(key, default)


class Model(LayoutProvider):
    """Stands in for the layouts a model makes, and counts what it is asked."""
    name = "llm-layout"
    asked = 0

    def get_layout(self, dashboard, form_factor, context=None):
        self.asked += 1
        return layout("map")


@pytest.fixture
def box(tmp_path):
    """A server with its layout on the screen, as after a start; `made_by` as [layout] sources."""
    folder, custom = tmp_path / "layouts", tmp_path / "custom"
    folder.mkdir()
    said = []

    def start(*made_by, model=None):
        static = StaticLayoutProvider(
            config=Settings(**{"layout.custom_dir": str(custom)}), layouts_dir=str(folder), log_func=said.append)
        backends = {"static": static, "llm": model}
        chain = LayoutProviderChain(providers=[backends[name] for name in made_by or ("static",)])
        ctx = FeedContext(
            providers=SimpleNamespace(layout=lambda: chain), config=Settings(), secrets=Settings(),
            store=SpoolStore(str(tmp_path / "spool")), log=said.append,
            get_gps=dict, get_motion=dict, get_anchor=dict)
        policy = _LayoutPolicy(ctx, "llm" in made_by, "home", "landscape")
        fetch = _make_layout_fetch(ctx, "home", "landscape", policy)

        def due():
            return policy.needs_refresh(ctx.store.read("layout.landscape"))

        def look():
            """What the scheduler does every few seconds."""
            if due():
                doc, source = fetch()
                ctx.store.write("layout.landscape", doc, source=source)
            return ctx.store.data("layout.landscape")

        return SimpleNamespace(ctx=ctx, due=due, look=look,
                               source=lambda: ctx.store.read("layout.landscape")["source"])

    def write(doc):
        text = doc if isinstance(doc, str) else json.dumps(doc)
        (folder / "home.landscape.json").write_text(text)

    write(layout())
    return SimpleNamespace(start=start, write=write, said=said, custom=CustomLayoutStore(str(custom)))


def test_a_layout_a_deploy_brought_shows_after_the_restart(box):
    assert box.start().look() == layout("clock")
    box.write(layout("map"))
    server = box.start()     # its store still has the layout from before
    assert server.due() and server.look() == layout("map")
    assert not server.due()


def test_and_while_the_server_runs(box):
    server = box.start()
    server.look()
    assert not server.due()
    box.write(layout("map"))
    assert server.look() == layout("map") and not server.due()


def test_the_same_layout_written_again_is_no_change(box):
    server = box.start()
    server.look()
    box.write(json.dumps(layout(), indent=4))
    assert not server.due()


def test_a_pinned_one_is_pinned_as_the_file_has_it_now(box):
    model = Model()
    server = box.start("llm", "static", model=model)
    assert respool_layout(server.ctx, "landscape", "static") == ["landscape"]
    box.write(layout("photo-carousel"))
    assert server.look() == layout("photo-carousel")
    assert server.source()["pinned"] is True and model.asked == 0


def test_a_layout_a_model_made_does_not_go_back_to_it_for_a_file(box):
    model = Model()
    server = box.start("llm", "static", model=model)
    assert server.look() == layout("map") and model.asked == 1
    box.write(layout("photo-carousel"))
    assert not server.due() and server.look() == layout("map") and model.asked == 1


def test_a_figure_in_a_warning_is_no_reason_for_a_new_layout(box):
    """The fridge at 47 and then at 48 degrees: a model was asked for a layout each time."""
    model = Model()
    screen = box.start("llm", model=model)

    def warn(*said):
        screen.ctx.store.write("alerts", {"panes": {"victron-temps": [
            {"message": text, "severity": severity} for text, severity in said]} if said else {}})
        shown = screen.ctx.store.read("layout.landscape")
        if shown:   # past the ten minutes that a warning waits after a new layout
            shown["updated"] = (datetime.now() - timedelta(minutes=11)).isoformat()
            screen.ctx.store._envelopes["layout.landscape"] = shown
        screen.look()
        return model.asked
    first = warn(("Fridge at 47", "warning"))
    assert warn(("Fridge at 48", "warning")) == first
    assert warn(("Fridge at 60", "critical")) == first + 1
    assert warn() == first + 2


def test_a_layout_set_from_outside_stays(box):
    box.custom.push("home", "landscape", layout("photo-carousel"), by="assistant")
    server = box.start()
    assert server.look() == layout("photo-carousel")
    box.write(layout("map"))
    assert not server.due() and server.look() == layout("photo-carousel")
    box.custom.push("home", "landscape", None, by="assistant")
    assert server.look() == layout("map")


def test_a_file_that_does_not_hold_changes_nothing_and_is_named_once(box):
    server = box.start()
    server.look()
    box.write('{"schema": "nope"}')
    assert [server.due() for _ in range(5)] == [False] * 5
    assert server.look() == layout("clock")
    assert len([line for line in box.said if "INVALID" in line]) == 1

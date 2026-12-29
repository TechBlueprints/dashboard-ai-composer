"""Captions for family photos: the prompt, the store, the photo's way to the
LLM, and the step in the activities feed."""

import json

from providers.llm.base import LLMProviderChain
from providers.llm.openwebui import OpenWebUIProvider
from providers.poi import photo_caption as pc
from spool import feeds


# ---------------------------------------------------------------------------
# Prompt and answer
# ---------------------------------------------------------------------------

def test_prompt_carries_the_place_and_only_the_expanders_description():
    poi = {"name": "Juniper Park · 2021", "osm_tag": "leisure=park", "year": 2021,
           "description": "A large city park with a pond.", "description_source": "ai"}
    prompt = pc.build_prompt(poi, park=None)
    assert "Place: Juniper Park" in prompt
    assert "Map type: leisure=park" in prompt
    assert "About the place: A large city park with a pond." in prompt

    # Immich's own place name for the photo is not passed on
    poi = {"name": "Juniper Park · 2021", "description": "Barlow, Vermont"}
    assert "Barlow" not in pc.build_prompt(poi)


def test_prompt_for_a_photo_with_no_known_place():
    assert "none" in pc.build_prompt({"name": "Family photo"})
    prompt = pc.build_prompt({"name": "Family photo · 2024", "year": 2024}, park="Epcot")
    assert "Place:" not in prompt and "Theme park: Epcot" in prompt


def test_clean_keeps_a_caption_and_drops_what_is_not_one():
    assert pc.clean('  "This photo shows a girl on a carousel.\nIt is a classic ride."  ') == \
        "A girl on a carousel. It is a classic ride."
    assert pc.clean("") is None
    assert pc.clean("Too short.") is None
    assert pc.clean("I'm sorry, I cannot describe the people in this picture.") is None
    long = "A boy feeds a goat at the petting farm. " * 20
    cut = pc.clean(long)
    assert cut and len(cut) <= 210 and cut.endswith(".")
    # One sentence too long to cut at a sentence end is not shown
    assert pc.clean("A boy feeds a goat " + "and another goat " * 20 + "at the farm.") is None


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------

def test_store_keeps_captions_across_restarts(tmp_path):
    path = str(tmp_path / "photo-captions.json")
    store = pc.PhotoCaptions(path)
    assert store.get("a1") is None
    store.put("a1", "Juniper Park", "Two children feed ducks at the pond.")
    store.save()

    again = pc.PhotoCaptions(path)
    assert again.get("a1") == "Two children feed ducks at the pond."
    assert again.get("a1", "Juniper Park") == "Two children feed ducks at the pond."
    # A caption written for another place name is not reused for this one
    assert again.get("a1", "Riverside Park") is None


def test_store_survives_a_broken_file(tmp_path):
    path = tmp_path / "photo-captions.json"
    path.write_text("{not json")
    logs = []
    store = pc.PhotoCaptions(str(path), logs.append)
    assert len(store) == 0 and logs


# ---------------------------------------------------------------------------
# The photo's way to the LLM
# ---------------------------------------------------------------------------

def test_openwebui_user_turn_with_a_photo():
    assert OpenWebUIProvider._user_content("hello", None) == "hello"
    parts = OpenWebUIProvider._user_content("hello", [b"\xff\xd8jpeg"])
    assert parts[0] == {"type": "text", "text": "hello"}
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


class _Outside:
    """A provider that takes no images (an outside service)."""
    name = "outside"

    def __init__(self):
        self.calls = 0

    def complete(self, prompt, **kwargs):
        self.calls += 1
        return "from outside"


class _House:
    name = "house"
    supports_images = True

    def __init__(self):
        self.images = None

    def complete(self, prompt, images=None, **kwargs):
        self.images = images
        return "from the house"


def test_a_photo_only_goes_to_a_provider_that_takes_images():
    chain = LLMProviderChain.__new__(LLMProviderChain)
    outside, house = _Outside(), _House()
    chain._providers = [(outside, None, {}), (house, None, {})]
    chain.last_sources = []

    assert chain.complete("caption this", images=[b"jpeg"]) == "from the house"
    assert outside.calls == 0 and house.images == [b"jpeg"]
    # Without a photo the chain's order is unchanged
    assert chain.complete("plain") == "from outside"


# ---------------------------------------------------------------------------
# The step in the activities feed
# ---------------------------------------------------------------------------

class _Config:
    def __init__(self, tmp_path, **values):
        self._values = {"poi.caption_photos": True,
                        "photo-caption.llms": "openwebui(model: house-model)",
                        "paths.cache_dir": str(tmp_path), **values}

    def get(self, key, default=None):
        return self._values.get(key, default)

    def get_bool(self, key, default=False):
        return self._values.get(key, default)

    def get_int(self, key, default=0):
        return self._values.get(key, default)


class _LLM:
    def __init__(self, answer="A dog watches two ducks resting on the grass beside the old mill pond."):
        self.answer = answer
        self.calls = []

    def complete(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        return self.answer


class _Ctx:
    def __init__(self, tmp_path, llm, **values):
        self.config = _Config(tmp_path, **values)
        self.logs = []
        self.log = self.logs.append
        self._llm = llm

        class Providers:
            def llm(_, purpose):
                assert purpose == "photo-caption"
                return llm
        self.providers = Providers()


class _Immich:
    def __init__(self):
        self.fetched = []

    def preview(self, asset_id):
        self.fetched.append(asset_id)
        return b"jpeg-" + asset_id.encode()


def _tiles():
    return [
        {"asset_id": "a1", "name": "Juniper Park · 2021", "year": 2021,
         "lat": 44.47, "lon": -72.98, "osm_tag": "leisure=park",
         "description": "A large city park.", "description_source": "ai"},
        {"asset_id": "a2", "name": "Alder Bend City, Vermont · 2019", "year": 2019,
         "lat": 44.50, "lon": -73.00, "description": ""},
    ]


def test_tiles_get_a_caption_once(tmp_path):
    feeds._PHOTO_CAPTIONS.clear()
    llm, immich = _LLM(), _Immich()
    ctx = _Ctx(tmp_path, llm)
    tiles = _tiles()
    feeds._caption_memory_tiles(ctx, immich, tiles)

    assert [t["description"] for t in tiles] == [llm.answer, llm.answer]
    assert sorted(immich.fetched) == ["a1", "a2"]
    prompt, kwargs = next(c for c in llm.calls if "Juniper Park" in c[0])
    assert "About the place: A large city park." in prompt
    assert kwargs["images"] == [b"jpeg-a1"] and kwargs["web_search"] is False
    saved = json.loads((tmp_path / "photo-captions.json").read_text())
    assert saved["a1"]["place"] == "Juniper Park"

    # The next search asks nothing: the captions are on disk
    feeds._PHOTO_CAPTIONS.clear()
    llm2, immich2 = _LLM("never used, never used, never used"), _Immich()
    again = _tiles()
    feeds._caption_memory_tiles(_Ctx(tmp_path, llm2), immich2, again)
    assert not llm2.calls and not immich2.fetched
    assert again[0]["description"] == llm.answer


def test_no_caption_keeps_the_place_description(tmp_path):
    feeds._PHOTO_CAPTIONS.clear()
    tiles = _tiles()
    feeds._caption_memory_tiles(_Ctx(tmp_path, _LLM(answer="")), _Immich(), tiles)
    assert tiles[0]["description"] == "A large city park."
    assert not (tmp_path / "photo-captions.json").exists()


def test_off_without_the_setting_or_the_llms_line(tmp_path):
    feeds._PHOTO_CAPTIONS.clear()
    for values in ({"poi.caption_photos": False}, {"photo-caption.llms": ""}):
        llm, tiles = _LLM(), _tiles()
        feeds._caption_memory_tiles(_Ctx(tmp_path, llm, **values), _Immich(), tiles)
        assert not llm.calls and tiles[0]["description"] == "A large city park."


def test_past_the_budget_nothing_new_starts(tmp_path):
    feeds._PHOTO_CAPTIONS.clear()
    llm, tiles = _LLM(), _tiles()
    ctx = _Ctx(tmp_path, llm, **{"poi.photo_caption_budget_seconds": -1})
    feeds._caption_memory_tiles(ctx, _Immich(), tiles)
    assert not llm.calls
    assert any("2 left for the next search" in line for line in ctx.logs)

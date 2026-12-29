"""
Board-quality fixes, 2026-11-17 (Alder Bend City board):
  1. blocklist worship/cemetery terms match name + tags only, not descriptions
  2. zoo enclosures / minor features inside a listed venue are dropped
  3. same-building name variants are merged

Run with: server/.venv/bin/python -m pytest tests/test_poi_board_dedup.py -v
"""

from math import cos, radians
from unittest.mock import patch

import pytest

from providers.poi import place_match as pm
from providers.poi.configurable import ConfigurablePOIProvider
from providers.poi.family_friendly import FamilyFriendlyPOIProvider
from providers.poi.osm import OSMProvider

# Fenwick Zoo, Alder Bend City
ZOO = (44.52, -72.90)


def _offset(lat, lon, north_m=0.0, east_m=0.0):
    """A point north_m / east_m metres from (lat, lon)."""
    return lat + north_m / 111320.0, lon + east_m / (111320.0 * cos(radians(lat)))


def _poi(name, lat, lon, osm_type="attraction", **kw):
    d = {"name": name, "lat": lat, "lon": lon, "osm_type": osm_type,
         "category": kw.pop("category", "unique"), "distance_miles": kw.pop("dm", 5.0)}
    d.update(kw)
    return d


def _family(location="Alder Bend City, Vermont"):
    class Inner:
        name = "inner"
    f = FamilyFriendlyPOIProvider(Inner(), llm_provider=None)
    f._location_context = location
    return f


def _provider(location="Alder Bend City, Vermont"):
    p = ConfigurablePOIProvider(config=None, secrets=None)
    p.set_location_context(location)
    return p


# ------------------------------------------------------------------ 1. blocklist

class TestBlocklistNameOnly:
    CHURCH_DESC = ("Looked after by a congregation of Latter-day Saints, this museum shows "
                   "how a village church was built, with tools that kids may try.")

    def test_museum_whose_description_mentions_the_church_is_kept(self, capsys):
        pois = [{"name": "Village Church Museum", "description": self.CHURCH_DESC},
                {"name": "Old Mills Heritage Park",
                 "description": "A farm village as it was in 1890, with a mill that Latter-day "
                                "Saints built; an old cemetery sits nearby."}]
        out = _family()._filter_with_blocklist(pois)
        assert [p["name"] for p in out] == ["Village Church Museum",
                                            "Old Mills Heritage Park"]
        assert "Blocked" not in capsys.readouterr().out

    def test_ward_and_meetinghouse_blocked_by_name(self):
        pois = [{"name": "Riverside LDS Ward", "description": "A building."},
                {"name": "The Church of Jesus Christ of Latter-day Saints", "description": ""},
                {"name": "Riverside LDS Stake Center", "description": ""}]
        assert _family()._filter_with_blocklist(pois) == []

    def test_place_of_worship_blocked_by_tag(self, capsys):
        pois = [{"name": "Ridgeline Chapel", "description": "A quiet building.",
                 "tags": "amenity=place_of_worship"}]
        assert _family()._filter_with_blocklist(pois) == []
        assert "amenity=place_of_worship" in capsys.readouterr().out

    def test_landmark_church_mapped_as_attraction_is_kept(self):
        pois = [{"name": "Cathedral of Saint Agnes", "description": "A landmark cathedral.",
                 "tags": "amenity=place_of_worship;tourism=attraction"}]
        assert len(_family()._filter_with_blocklist(pois)) == 1

    def test_cemetery_by_name_or_tag_blocked_but_not_by_description(self):
        pois = [{"name": "Example City Cemetery", "description": "Historic grounds."},
                {"name": "Quiet Grove", "description": "", "tags": "amenity=grave_yard"},
                {"name": "Example Gardens", "description": "A park beside the city cemetery "
                                                           "with a playground and ball fields."}]
        out = _family()._filter_with_blocklist(pois)
        assert [p["name"] for p in out] == ["Example Gardens"]

    def test_adult_and_cannabis_terms_still_match_descriptions(self):
        pois = [{"name": "The Velvet Room", "description": "A burlesque lounge downtown."},
                {"name": "Green Leaf", "description": "A cannabis dispensary."},
                {"name": "Juniper Park", "description": "A large city park."}]
        out = _family()._filter_with_blocklist(pois)
        assert [p["name"] for p in out] == ["Juniper Park"]


    @pytest.mark.parametrize("name,tags,kept", [
        ("Example Gentlemen's Club", "", False), ("Example Gentlemen\u2019s Club", "", False),
        ("Rick\u2019s Cabaret", "", False), ("Example Playhouse Lounge", "", False),
        ("Example Playhouse", "", True), ("Kids Playhouse Cafe", "", True),
        ("Example Memorial Park", "", False), ("Example Memorial Park & Mortuary", "leisure=park", False),
        ("Example Memorial Park", "leisure=park", True), ("Veterans Memorial Park", "", True),
        ("Veteran\u2019s Memorial Park", "", True), ("Example War Memorial Park", "", True)])
    def test_names_that_the_list_judges(self, name, tags, kept):
        """The usual spelling of a gentlemen's club was missing; a theatre and a park with a
        memorial were dropped."""
        assert bool(_family()._filter_with_blocklist([{"name": name, "tags": tags}])) is kept

    def test_the_config_adds_venues_of_ones_own_area(self):
        """The general list knows national chains; a local bar's name is the config's to give,
        and is a whole name: "The Lantern" is not "The Lanterns Cafe"."""
        class Inner:
            name = "inner"
        f = FamilyFriendlyPOIProvider(Inner(), blocked_words=["The Lantern", " ", ""])
        pois = [{"name": "The Lantern"}, {"name": "Pool Hall", "description": "Next door to the lantern."},
                {"name": "The Lanterns Cafe"}, {"name": "Juniper Park"}]
        assert [p["name"] for p in f._filter_with_blocklist(pois)] == ["The Lanterns Cafe", "Juniper Park"]

    def test_the_registry_hands_those_words_over(self, monkeypatch):
        from providers.registry import ProviderRegistry
        registry = ProviderRegistry()
        monkeypatch.setattr(registry, "instantiate", lambda *a, **k: object())
        config = type("Config", (), {"get": lambda self, key, default=None: {
            "family-filter.blocked_words": "the lantern, club example"}.get(key, default)})()
        made = registry._instantiate_family_friendly_poi(FamilyFriendlyPOIProvider, None, config, {})
        assert made._blocked_words == ["the lantern", "club example"]


# ------------------------------------------------------------------ place_match

class TestSamePlace:
    STOP = pm.locality_tokens("Alder Bend City, Vermont")

    def test_tokens_drop_generic_and_locality_words(self):
        assert pm.significant_tokens("Hale Home Museum Of Vermont Quilt Arts", self.STOP) == {
            "hale", "home", "quilt", "art"}
        assert pm.significant_tokens("Museum of Vermont Quilt Art", self.STOP) == {"quilt", "art"}
        assert pm.significant_tokens("Vermont's Fenwick Zoo", self.STOP) == {"fenwick", "zoo"}

    def test_same_building_two_names(self):
        a = _poi("Hale Home Museum Of Vermont Quilt Arts", 44.47, -72.98, "museum")
        lat, lon = _offset(44.47, -72.98, north_m=20, east_m=10)
        b = _poi("Museum of Vermont Quilt Art", lat, lon, "museum")
        assert pm.same_place(a, b, self.STOP)

    def test_fenwick_zoo_variants(self):
        a = _poi("Fenwick Zoo", *ZOO, "zoo")
        lat, lon = _offset(*ZOO, north_m=30)
        assert pm.same_place(a, _poi("Vermont's Fenwick Zoo", lat, lon, "zoo"), self.STOP)

    def test_different_museums_side_by_side_kept(self):
        a = _poi("Natural History Museum of Vermont", 44.51, -72.93, "museum")
        lat, lon = _offset(44.51, -72.93, east_m=60)
        b = _poi("Botanic Garden Visitor Center", lat, lon, "museum")
        assert not pm.same_place(a, b, self.STOP)

    def test_shared_town_name_is_not_overlap(self):
        a = _poi("Alder Bend City Library", 44.50, -73.00)
        lat, lon = _offset(44.50, -73.00, east_m=50)
        b = _poi("Alder Bend City Hall", lat, lon)
        assert not pm.same_place(a, b, self.STOP)
        # ... and without the locality stop-words they WOULD look alike.
        assert pm.same_place(a, b)

    def test_same_words_but_far_apart(self):
        a = _poi("Quilt Art Museum", 44.47, -72.98)
        lat, lon = _offset(44.47, -72.98, north_m=300)
        assert not pm.same_place(a, _poi("Museum of Quilt Art", lat, lon), self.STOP)

    def test_needs_real_coordinates(self):
        a = _poi("Fenwick Zoo", *ZOO)
        b = {"name": "Vermont's Fenwick Zoo", "lat": ZOO[0], "lon": ZOO[1], "coords_ai_generated": True}
        assert not pm.same_place(a, b, self.STOP)
        assert not pm.same_place(a, {"name": "Vermont's Fenwick Zoo"}, self.STOP)

    def test_prefer_curated_then_longer_name(self):
        a = {"name": "Museum of Vermont Quilt Art"}
        b = {"name": "Hale Home Museum Of Vermont Quilt Arts"}
        assert pm.prefer(a, b) is b
        assert pm.prefer(b, a) is b
        c = {"name": "Fenwick Zoo", "source": "osm"}
        d = {"name": "Zoo", "source": "llm"}
        assert pm.prefer(c, d) is d


class TestMergeSamePlace:
    def test_merges_and_keeps_longer_name_in_place(self, capsys):
        a = _poi("Museum of Vermont Quilt Art", 44.47, -72.98, "museum", category="museum")
        lat, lon = _offset(44.47, -72.98, north_m=15)
        b = _poi("Hale Home Museum Of Vermont Quilt Arts", lat, lon, "museum", category="museum",
                 website="https://quiltart.example/hale-home-museum/")
        c = _poi("Linden Aviary", *_offset(44.47, -72.98, north_m=400), "zoo", category="museum")
        out = _provider()._merge_same_place([a, b, c], "museum")
        assert [p["name"] for p in out] == ["Hale Home Museum Of Vermont Quilt Arts", "Linden Aviary"]
        assert "museum merged 'Museum of Vermont Quilt Art' into 'Hale Home Museum Of Vermont Quilt Arts'" \
            in capsys.readouterr().out

    def test_llm_twin_absorbed_as_pick(self):
        osm = _poi("Fenwick Zoo", *ZOO, "zoo", category="kids", source="osm", description="zoo")
        llm = {"name": "Vermont's Fenwick Zoo", "source": "llm", "category": "kids",
               "lat": ZOO[0], "lon": ZOO[1], "coords_ai_generated": False,
               "description": "A 42-acre zoo with 800 animals, a train and a carousel.",
               "llm_source_url": "https://www.fenwickzoo.example/"}
        out = _provider()._merge_same_place([osm, llm], "kids")
        assert len(out) == 1
        assert out[0]["name"] == "Vermont's Fenwick Zoo"

    def test_unrelated_neighbours_untouched(self):
        a = _poi("Harlan Planetarium", 44.53, -73.02, "museum")
        b = _poi("Discovery Arcade", *_offset(44.53, -73.02, east_m=70), "museum")
        assert len(_provider()._merge_same_place([a, b], "museum")) == 2


class TestCrossCategoryMerge:
    def test_family_dedup_merges_same_place_across_categories(self, capsys):
        kids = [_poi("Fenwick Zoo", *ZOO, "zoo", category="kids")]
        unique = [_poi("Vermont's Fenwick Zoo", *_offset(*ZOO, north_m=20), "zoo", category="unique"),
                  _poi("Orrin Sculpture Garden", 44.48, -73.03, "attraction")]
        out = _family()._dedup_across_categories({"kids": kids, "unique": unique})
        assert [p["name"] for p in out["kids"]] == ["Fenwick Zoo"]
        assert [p["name"] for p in out["unique"]] == ["Orrin Sculpture Garden"]
        assert "Merged 'Vermont's Fenwick Zoo' (unique) into 'Fenwick Zoo'" in capsys.readouterr().out

    def test_configurable_dedup_does_the_same(self):
        kids = [_poi("Fenwick Zoo", *ZOO, "zoo", category="kids")]
        unique = [_poi("Vermont's Fenwick Zoo", *_offset(*ZOO, north_m=20), "zoo", category="unique")]
        out = _provider()._dedup_across_categories({"kids": kids, "unique": unique})
        assert out["unique"] == []


# ------------------------------------------------------------------ 2. containment

class TestContainment:
    def _zoo(self):
        return _poi("Fenwick Zoo", *ZOO, "zoo", category="kids", website="https://fenwickzoo.example")

    def test_enclosure_inside_listed_zoo_dropped(self, capsys):
        prov = _provider()
        prov._register_venues([self._zoo()])          # kids category ran first
        pool = [_poi("Grizzly Bear", *_offset(*ZOO, north_m=120, east_m=80)),
                _poi("Amur Leopard", *_offset(*ZOO, north_m=-150)),
                _poi("Orrin Sculpture Garden", 44.48, -73.03),
                _poi("Moose", *_offset(*ZOO, east_m=200), "artwork")]
        out = prov._drop_contained(pool, "unique", limit=1)
        assert [p["name"] for p in out] == ["Orrin Sculpture Garden"]
        assert "unique contained in Fenwick Zoo: dropped 3 (Grizzly Bear, Amur Leopard, Moose)" \
            in capsys.readouterr().out

    def test_tagged_enclosure_dropped_without_any_venue(self, capsys):
        prov = _provider()
        pool = [_poi("Polar Bear", 44.52, -72.90, tags="tourism=attraction;attraction=animal"),
                _poi("Snow Leopard", 44.52, -72.90, tags="tourism=attraction;zoo=enclosure"),
                _poi("Lion Gate", 44.55, -73.01, tags="tourism=attraction")]
        out = prov._drop_contained(pool, "unique", limit=1)
        assert [p["name"] for p in out] == ["Lion Gate"]
        assert "zoo enclosures: dropped 2 (Polar Bear, Snow Leopard)" in capsys.readouterr().out

    def test_features_with_own_website_or_wikipedia_kept(self):
        prov = _provider()
        prov._register_venues([self._zoo()])
        pool = [_poi("Zoo Carousel", *_offset(*ZOO, north_m=50), website="https://x.example"),
                _poi("Zoo Train", *_offset(*ZOO, north_m=60), wikipedia_tag="en:Zoo Train")]
        assert len(prov._drop_contained(pool, "unique", limit=1)) == 2

    def test_venue_types_and_llm_picks_are_never_minor(self):
        prov = _provider()
        park = _poi("Juniper Park", 44.47, -72.98, "park", category="outdoor")
        prov._register_venues([park])
        pool = [_poi("Linden Aviary", *_offset(44.47, -72.98, north_m=150), "zoo"),
                _poi("Hale Home Museum", *_offset(44.47, -72.98, north_m=20), "museum"),
                _poi("Swan Boat Landing", *_offset(44.47, -72.98, north_m=90),
                     llm_pick=True)]
        assert len(prov._drop_contained(pool, "unique", limit=1)) == 3

    def test_radius_depends_on_venue_type(self):
        prov = _provider()
        museum = _poi("Vermont Museum of Fine Arts", 44.49, -72.95, "museum")
        prov._register_venues([museum])
        near = _poi("Sculpture A", *_offset(44.49, -72.95, north_m=100), "artwork")
        far = _poi("Sculpture B", *_offset(44.49, -72.95, north_m=300), "artwork")
        out = prov._drop_contained([near, far], "unique", limit=1)
        assert [p["name"] for p in out] == ["Sculpture B"]   # 300 m > museum's 150 m
        assert pm.venue_radius_m(self._zoo()) == 400

    def test_floor_keeps_nearest_contained_when_pool_is_thin(self, capsys):
        prov = _provider()
        park = _poi("Riverside Park", 43.90, -72.20, "park", category="outdoor")
        prov._register_venues([park])
        pool = [_poi("Riverside Playground", *_offset(43.90, -72.20, north_m=40),
                     "playground", category="kids", dm=1.0),
                _poi("Tot Lot", *_offset(43.90, -72.20, north_m=90), "playground",
                     category="kids", dm=1.2)]
        out = prov._drop_contained(pool, "kids", limit=1)
        assert [p["name"] for p in out] == ["Riverside Playground"]
        log = capsys.readouterr().out
        assert "kids kept 1 contained features to reach 1" in log
        assert "contained in Riverside Park: dropped 1 (Tot Lot)" in log

    def test_registry_resets_each_sweep(self):
        prov = _provider()
        prov._register_venues([self._zoo()])
        assert len(prov._sweep_venues) == 1
        prov._categories = {}
        prov.search_all_categories(44.50, -73.00)
        assert prov._sweep_venues == []


class TestOSMIngestion:
    ELEMENTS = {"elements": [
        {"type": "node", "lat": 44.52, "lon": -72.91,
         "tags": {"name": "Grizzly Bear", "tourism": "attraction", "attraction": "animal"}},
        {"type": "node", "lat": 44.55, "lon": -73.01,
         "tags": {"name": "Lion Gate", "tourism": "attraction", "historic": "monument",
                  "religion": "christian"}},
    ]}

    def test_enclosures_skipped_and_tags_carried(self, capsys):
        with patch("providers.poi.osm.overpass_query", return_value=self.ELEMENTS):
            out = OSMProvider().search(lat=44.50, lon=-73.00, category="unique")
        names = [p["name"] for p in out]
        assert "Grizzly Bear" not in names and "Lion Gate" in names
        gate = out[names.index("Lion Gate")]
        assert gate["tags"] == "tourism=attraction;historic=monument"   # curated keys only
        assert "skipped 1 zoo enclosures: Grizzly Bear" in capsys.readouterr().out

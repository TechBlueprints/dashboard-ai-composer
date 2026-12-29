"""
Guards added 2026-10-18 after a 19-hour kiosk journal review of the POI
pipeline: breaker-aware retries, the geocode result-class filter, and the
description expander's hallucination guard.

Run with: server/.venv/bin/python -m pytest tests/test_poi_pipeline_guards.py -v
"""

from types import SimpleNamespace

import pytest

from providers.llm.base import LLMProviderChain, llm_available
from providers.poi.configurable import DEFAULT_CATEGORIES, ConfigurablePOIProvider
from providers.poi.family_friendly import FamilyFriendlyPOIProvider


# --------------------------------------------------------------------------
# Test doubles
# --------------------------------------------------------------------------

class _ScriptedLLM:
    """complete_json returns the scripted answers in order; records calls."""

    def __init__(self, answers, available=True):
        self._answers = list(answers)
        self.available = available
        self.calls = []

    def is_available(self):
        return self.available

    def complete_json(self, prompt, **kwargs):
        self.calls.append((prompt, kwargs))
        if self._answers:
            return self._answers.pop(0)
        return None


class _NoHook:
    """An LLM double without is_available — must count as available."""

    def __init__(self, answers):
        self._answers = list(answers)
        self.calls = 0

    def complete_json(self, prompt, **kwargs):
        self.calls += 1
        return self._answers.pop(0) if self._answers else None


class _Inner:
    name = "inner"

    def __init__(self, pois):
        self._pois = pois

    def search(self, lat, lon, category, radius_meters=40000, limit=20):
        return list(self._pois)

    def supports_category(self, c):
        return True

    def enrich(self, poi, lat=None, lon=None):
        return poi


class _Geocoder:
    """Returns the scripted hit for each query (None when missing)."""

    def __init__(self, hits, town="Brindle, Vermont"):
        self.hits = hits
        self.town = town
        self.queries = []
        self.reverse_calls = 0

    def geocode(self, query, near_lat=None, near_lon=None):
        self.queries.append(query)
        return self.hits.get(query)

    def reverse_geocode(self, lat, lon):
        self.reverse_calls += 1
        return self.town


def _hit(lat, lon, klass, typ, address="somewhere, Brindle County, Vermont"):
    return {"lat": lat, "lon": lon, "class": klass, "type": typ,
            "formatted_address": address, "place_id": 1}


def _provider(**kwargs):
    return ConfigurablePOIProvider(config=None, secrets=None, **kwargs)


# --------------------------------------------------------------------------
# 1. Breaker-aware retries
# --------------------------------------------------------------------------

class TestLLMAvailable:
    def test_plain_objects_count_as_available(self):
        assert llm_available(None)
        assert llm_available(object())
        assert llm_available([])

    def test_single_provider_hook(self):
        assert llm_available(_ScriptedLLM([], available=True))
        assert not llm_available(_ScriptedLLM([], available=False))

    def test_chain_is_available_while_any_provider_is(self):
        chain = LLMProviderChain.__new__(LLMProviderChain)
        chain._providers = [(_ScriptedLLM([], available=False), None, {}),
                            (_ScriptedLLM([], available=True), None, {})]
        assert chain.is_available()
        chain._providers = [(_ScriptedLLM([], available=False), None, {})]
        assert not chain.is_available()

    def test_chain_default_json_timeout_is_600(self):
        import inspect
        sig = inspect.signature(LLMProviderChain.complete_json)
        assert sig.parameters["timeout"].default == 600


class TestFamilyFilterRetry:
    POIS = [{"name": "Wildflower Mini Golf"}, {"name": "Juniper Roadhouse"}]

    def test_retries_once_on_no_answer(self):
        llm = _ScriptedLLM([None, {"0": "approve", "1": "approve"}])
        ff = FamilyFriendlyPOIProvider(_Inner(self.POIS), llm)
        out = ff._filter_with_llm(list(self.POIS))
        assert len(llm.calls) == 2
        assert [p["name"] for p in out] == ["Wildflower Mini Golf", "Juniper Roadhouse"]

    def test_skips_retry_when_breaker_open(self, capsys):
        llm = _ScriptedLLM([None, {"0": "approve"}], available=False)
        ff = FamilyFriendlyPOIProvider(_Inner(self.POIS), llm)
        out = ff._filter_with_llm(list(self.POIS))
        # One call only, then the batch is kept (blocklist already ran).
        assert len(llm.calls) == 1
        assert len(out) == 2
        assert "marked down" in capsys.readouterr().out

    def test_wrong_shape_not_retried_and_fails_open(self):
        # The old failure mode ("[]" → None from the chain) is covered by the
        # None path; a list-shaped answer is simply invalid now: no retry.
        llm = _ScriptedLLM([["Wildflower Mini Golf"], {"0": "exclude"}])
        ff = FamilyFriendlyPOIProvider(_Inner(self.POIS), llm)
        out = ff._filter_with_llm(list(self.POIS))
        assert len(llm.calls) == 1
        assert len(out) == 2

    def test_uses_600s_timeout(self):
        llm = _ScriptedLLM([{"0": "approve", "1": "approve"}])
        FamilyFriendlyPOIProvider(_Inner(self.POIS), llm)._filter_with_llm(list(self.POIS))
        assert llm.calls[0][1]["timeout"] == 600

    def test_double_without_hook_still_retries(self):
        llm = _NoHook([None, {"0": "approve", "1": "exclude"}])
        ff = FamilyFriendlyPOIProvider(_Inner(self.POIS), llm)
        out = ff._filter_with_llm(list(self.POIS))
        assert llm.calls == 2
        assert [p["name"] for p in out] == ["Wildflower Mini Golf"]


class TestFamilyFilterPerIndex:
    NAMES = ["Alpha Park", "Bravo Museum", "Charlie Zoo", "Delta Cafe",
             "Echo Trail", "Foxtrot Farm", "Golf Lake", "Hotel Inn",
             "India Market", "Juliet Garden", "Kilo Arcade", "Lima Diner",
             "Mike Rink", "November Bakery", "Oscar Pool", "Papa Grill",
             "Quebec Gallery", "Romeo Ranch", "Sierra Falls", "Elmwood Cemetery"]

    def _pois(self, n=None):
        return [{"name": x} for x in self.NAMES[:n]]

    def test_prompt_lists_indices_and_asks_for_map(self):
        llm = _ScriptedLLM([{}])
        FamilyFriendlyPOIProvider(_Inner(self._pois(3)), llm)._filter_with_llm(self._pois(3))
        prompt = llm.calls[0][0]
        assert "[0] Alpha Park" in prompt and "[2] Charlie Zoo" in prompt
        assert 'mapping EVERY index' in prompt

    def test_exclude_verdict_drops_and_missing_index_approves(self, capsys):
        pois = self._pois()
        verdicts = {str(i): "approve" for i in range(19)}
        verdicts["19"] = "exclude"
        del verdicts["5"]  # omitted → approved
        llm = _ScriptedLLM([verdicts])
        out = FamilyFriendlyPOIProvider(_Inner(pois), llm)._filter_with_llm(list(pois))
        names = [p["name"] for p in out]
        assert "Elmwood Cemetery" not in names
        assert "Foxtrot Farm" in names and len(names) == 19
        log = capsys.readouterr().out
        assert "excluded: ['Elmwood Cemetery']" in log
        assert "1 indices missing" in log

    def test_verdict_variants(self):
        v = FamilyFriendlyPOIProvider._verdict_is_exclude
        assert v("exclude") and v("Excluded") and v({"verdict": "exclude", "reason": "cemetery"})
        assert not v("approve") and not v(None) and not v("") and not v({"verdict": "approve"})

    def test_truncated_approval_fails_open(self, capsys):
        pois = self._pois()
        verdicts = {str(i): ("approve" if i < 4 else "exclude") for i in range(20)}
        llm = _ScriptedLLM([verdicts])
        out = FamilyFriendlyPOIProvider(_Inner(pois), llm)._filter_with_llm(list(pois))
        # Fail-open keeps the batch; the blocklist safety net still drops the cemetery.
        assert len(out) == 19 and "Elmwood Cemetery" not in [p["name"] for p in out]
        assert "approved only 4/20" in capsys.readouterr().out

    def test_majority_approval_still_filters(self):
        pois = self._pois(6)
        llm = _ScriptedLLM([{"0": "approve", "1": "approve", "2": "approve",
                             "3": "exclude", "4": "approve", "5": "exclude"}])
        out = FamilyFriendlyPOIProvider(_Inner(pois), llm)._filter_with_llm(list(pois))
        assert [p["name"] for p in out] == ["Alpha Park", "Bravo Museum", "Charlie Zoo", "Echo Trail"]

    def test_small_batch_exclusion_respected(self):
        # 1 of 2 excluded is a real verdict, not a truncated list.
        pois = [{"name": "Fenwick Zoo"}, {"name": "Centerfolds"}]
        llm = _ScriptedLLM([{"0": "approve", "1": "exclude"}])
        out = FamilyFriendlyPOIProvider(_Inner(pois), llm)._filter_with_llm(list(pois))
        assert [p["name"] for p in out] == ["Fenwick Zoo"]


class TestRanker:
    def _pois(self):
        return [{"name": f"P{i}", "distance_miles": float(i)} for i in range(6)]

    def _rank(self, answer):
        llm = _ScriptedLLM([answer])
        prov = _provider(llm_provider=llm)
        out = prov._rank_with_ai(self._pois(), "kids", {"description": "kids"}, 3)
        return llm, out

    def test_full_pick_appends_nothing(self, capsys):
        llm, out = self._rank([4, 1, 0])
        assert [p["name"] for p in out] == ["P4", "P1", "P0"]
        log = capsys.readouterr().out
        assert "kids ranker kept 3 of 6, appended 0 unranked to reach 3" in log

    def test_short_pick_topped_up_from_remainder_in_order(self, capsys):
        llm, out = self._rank([4])
        assert [p["name"] for p in out] == ["P4", "P0", "P1"]
        log = capsys.readouterr().out
        assert "kept 1 of 6, appended 2 unranked to reach 3: P0, P1" in log

    def test_prompt_shape_and_kwargs(self):
        llm, _ = self._rank([0])
        prompt, kwargs = llm.calls[0]
        assert "[0] P0 (~0 mi away)" in prompt
        assert "JSON array of the selected indices" in prompt
        assert kwargs["reasoning"] == "off"
        assert kwargs["timeout"] == 600 and kwargs["web_search"] is False

    def test_digit_strings_dicts_and_legacy_names(self):
        _, out = self._rank(["2", {"index": 5}, "P1", 99, "nonsense", 2])
        assert [p["name"] for p in out] == ["P2", "P5", "P1"]

    def test_wrapped_object_answer(self):
        _, out = self._rank({"selected": [3, 2]})
        assert [p["name"] for p in out][:2] == ["P3", "P2"]

    def test_unusable_answer_returns_none(self):
        assert self._rank(["nothing", "matches"])[1] is None
        assert self._rank(None)[1] is None
        assert self._rank([])[1] is None


class TestExpanderRetry:
    def test_retries_once_when_available(self):
        llm = _ScriptedLLM([None, {"0": "A quiet town park with a playground and picnic tables."}])
        prov = _provider(description_expander_llm=llm)
        pois = [{"name": "Riverside Park", "category": "outdoor", "description": ""}]
        prov._expand_batch_with_llm(pois)
        assert len(llm.calls) == 2
        assert pois[0]["description_source"] == "ai"

    def test_skips_retry_when_breaker_open(self, capsys):
        llm = _ScriptedLLM([None, {"0": "never used"}], available=False)
        prov = _provider(description_expander_llm=llm)
        pois = [{"name": "Riverside Park", "category": "outdoor", "description": ""}]
        prov._expand_batch_with_llm(pois)
        assert len(llm.calls) == 1
        # Never blank: the LLM is down, so a template line is used.
        assert pois[0]["description"] == "Outdoor."
        assert pois[0]["description_source"] == "template"
        log = capsys.readouterr().out
        assert "marked down" in log and "using templates" in log


# --------------------------------------------------------------------------
# 2. Geocode result-class filter
# --------------------------------------------------------------------------

class TestGeocodeRejection:
    R = ConfigurablePOIProvider._geocode_rejection

    @pytest.mark.parametrize("klass,typ", [
        ("highway", "residential"), ("highway", "unclassified"),
        ("highway", "secondary"), ("highway", "tertiary"),
        ("highway", "rest_area"), ("place", "house"), ("place", "postcode"),
        ("boundary", "administrative"), ("route", "road"),
    ])
    def test_roads_and_addresses_rejected(self, klass, typ):
        assert self.R({"class": klass, "type": typ}) == f"{klass}/{typ}"

    @pytest.mark.parametrize("klass,typ", [
        ("amenity", "restaurant"), ("tourism", "attraction"),
        ("leisure", "park"), ("shop", "bakery"), ("natural", "peak"),
        ("historic", "monument"), ("building", "yes"), ("man_made", "pier"),
        ("sport", "golf"), ("office", "company"), ("craft", "brewery"),
        ("place", "village"), ("place", "locality"), ("place", "neighbourhood"),
        ("boundary", "protected_area"), ("boundary", "national_park"),
        ("landuse", "recreation_ground"), ("waterway", "dam"),
    ])
    def test_features_accepted(self, klass, typ):
        assert self.R({"class": klass, "type": typ}) is None

    def test_no_class_passes_through(self):
        # Google Places results carry no OSM class — nothing to judge by.
        assert self.R({"lat": 1, "lon": 2, "primary_type": "restaurant"}) is None
        assert self.R(None) is None


class TestGeocodePoisClassFilter:
    CENTER = (43.90, -72.20)  # Brindle, VT

    def _llm_poi(self, name, address=""):
        return {"name": name, "source": "llm", "coords_ai_generated": True,
                "llm_address": address, "category": "restaurant"}

    def test_road_hit_falls_through_and_poi_dropped(self, capsys):
        # Every variant resolves to a road: nothing usable, drop as unverifiable.
        geo = _Geocoder({
            "Barnaby's": _hit(43.91, -72.23, "highway", "unclassified"),
            "Barnaby's, Brindle County, Vermont": _hit(43.91, -72.23, "highway", "unclassified"),
            "Barnaby's, Vermont": _hit(43.91, -72.23, "highway", "unclassified"),
        })
        prov = _provider(geocoding_provider=geo)
        prov.set_location_context("Brindle County, Vermont")
        out = prov._geocode_pois([self._llm_poi("Barnaby's")], *self.CENTER)
        assert out == []
        log = capsys.readouterr().out
        assert "Geocode rejected for 'Barnaby's'" in log
        assert "highway/unclassified" in log
        assert "Dropped unverifiable AI POI: 'Barnaby's'" in log

    def test_road_hit_falls_through_to_feature_variant(self):
        # "name, address" lands on the street; the bare name finds the cafe.
        geo = _Geocoder({
            "Barnaby's, 17 Barnaby Ln, Brindle, VT": _hit(43.91, -72.23, "highway", "residential"),
            "17 Barnaby Ln, Brindle, VT": _hit(43.91, -72.23, "place", "house"),
            "Barnaby's": _hit(43.92, -72.24, "amenity", "restaurant",
                               "Barnaby's Grill, Barnaby Lane, Brindle, Vermont"),
        })
        prov = _provider(geocoding_provider=geo)
        out = prov._geocode_pois(
            [self._llm_poi("Barnaby's", "17 Barnaby Ln, Brindle, VT")], *self.CENTER)
        assert len(out) == 1
        assert out[0]["geocoded"] is True
        assert out[0]["address"].startswith("Barnaby's Grill")
        assert geo.queries == ["Barnaby's, 17 Barnaby Ln, Brindle, VT",
                               "17 Barnaby Ln, Brindle, VT", "Barnaby's"]

    def test_place_house_kept_as_last_resort_for_street_address(self, capsys):
        # Mill Burger: Nominatim knows only the building at its address.
        geo = _Geocoder({
            "Mill Burger, 40 N Elm St, Brindle, VT 05050": _hit(
                43.90, -72.20, "place", "house",
                "40, North Elm Street, Brindle, Brindle County, Vermont, 05050"),
            "40 N Elm St, Brindle, VT 05050": _hit(
                43.90, -72.20, "place", "house",
                "40, North Elm Street, Brindle, Brindle County, Vermont, 05050"),
        })
        prov = _provider(geocoding_provider=geo)
        prov.set_location_context("Brindle County, Vermont")
        out = prov._geocode_pois(
            [self._llm_poi("Mill Burger", "40 N Elm St, Brindle, VT 05050")], *self.CENTER)
        assert len(out) == 1
        assert out[0]["geocode_fallback"] == "street_address"
        assert out[0]["address"].startswith("40, North Elm Street")
        # Every bare-name variant was still tried first.
        assert geo.queries[-3:] == ["Mill Burger", "Mill Burger, Brindle County, Vermont",
                                    "Mill Burger, Vermont"]
        assert "Geocode fallback for 'Mill Burger'" in capsys.readouterr().out

    def test_street_only_hit_never_kept(self):
        # Depot at "12 N Foundry St" → the street itself: still dropped.
        geo = _Geocoder({
            "Depot, 12 N Foundry St, Brindle, VT": _hit(43.90, -72.20, "highway", "residential"),
            "12 N Foundry St, Brindle, VT": _hit(43.90, -72.20, "highway", "residential"),
        })
        prov = _provider(geocoding_provider=geo)
        out = prov._geocode_pois(
            [self._llm_poi("Depot", "12 N Foundry St, Brindle, VT")], *self.CENTER)
        assert out == []

    def test_place_house_not_kept_without_house_number(self):
        # A town-only address resolving to place/house is a coincidence.
        geo = _Geocoder({
            "Som Cafe, Brindle, VT": _hit(43.90, -72.20, "place", "house"),
        })
        prov = _provider(geocoding_provider=geo)
        out = prov._geocode_pois([self._llm_poi("Som Cafe", "Brindle, VT")], *self.CENTER)
        assert out == []

    def test_feature_beats_house_fallback(self):
        geo = _Geocoder({
            "Barnaby's, 17 Barnaby Ln, Brindle, VT": _hit(43.91, -72.23, "place", "house"),
            "17 Barnaby Ln, Brindle, VT": _hit(43.91, -72.23, "place", "house"),
            "Barnaby's": _hit(43.92, -72.24, "amenity", "restaurant"),
        })
        prov = _provider(geocoding_provider=geo)
        out = prov._geocode_pois(
            [self._llm_poi("Barnaby's", "17 Barnaby Ln, Brindle, VT")], *self.CENTER)
        assert len(out) == 1 and out[0]["lat"] == 43.92
        assert "geocode_fallback" not in out[0]

    def test_amenity_hit_accepted_first_try(self):
        geo = _Geocoder({
            "Speckled Hen Inn": _hit(43.89, -72.18, "amenity", "restaurant"),
        })
        prov = _provider(geocoding_provider=geo)
        out = prov._geocode_pois([self._llm_poi("Speckled Hen Inn")], *self.CENTER)
        assert len(out) == 1 and out[0]["lat"] == 43.89

    def test_structured_pois_untouched(self):
        # OSM POIs already have coordinates; the filter never touches them.
        geo = _Geocoder({"Som Place": _hit(43.89, -72.18, "highway", "residential")})
        prov = _provider(geocoding_provider=geo)
        poi = {"name": "Som Place", "lat": 44.3, "lon": -72.6, "source": "osm"}
        out = prov._geocode_pois([poi], *self.CENTER)
        assert out == [poi] and poi["lat"] == 44.3


# --------------------------------------------------------------------------
# 3. Expander hallucination guard
# --------------------------------------------------------------------------

class TestPoiFacts:
    def test_bare_feature_gets_type_and_town_no_distance(self):
        line = ConfigurablePOIProvider._poi_facts(
            {"name": "Tornado", "osm_type": "unknown", "osm_tag": "route=bicycle",
             "town": "Tannerville, Vermont", "distance": "18.2 mi"})
        assert line == ["in or near Tannerville, Vermont", "map type: route=bicycle"]
        assert not any("search" in f for f in line)

    def test_address_wins_over_town(self):
        line = ConfigurablePOIProvider._poi_facts(
            {"address": "Main St, Quarry City, Vermont", "town": "Quarry City, Vermont",
             "osm_type": "restaurant", "cuisine": "mexican", "distance_miles": 12.4})
        assert line == ["address: Main St, Quarry City, Vermont", "map type: restaurant",
                        "cuisine: mexican"]


class TestMetaSentenceStrip:
    S = ConfigurablePOIProvider._strip_meta_text

    def test_search_center_sentence_removed_others_kept(self):
        text = ("A community center with a gym and pool. It is situated roughly "
                "28 minutes from the search center. Families enjoy the splash pad.")
        assert self.S(text) == "A community center with a gym and pool. Families enjoy the splash pad."

    def test_album_and_route_filler_removed(self):
        text = ("A striking red barn. A perfect stop for your road-trip album! "
                "Worth a look along your route.")
        assert self.S(text) == "A striking red barn."

    def test_all_meta_yields_empty(self):
        assert self.S("Located within the search area.") == ""

    def test_bare_source_name_at_the_end_removed(self):
        assert self.S("A small gallery. OpenStreetMap.") == "A small gallery."
        kept = "Mapped by volunteers for OpenStreetMap. A small gallery."
        assert self.S(kept) == kept

    def test_clean_text_untouched(self):
        text = "A quiet lake with a boat ramp. Open year-round."
        assert self.S(text) == text


@pytest.mark.parametrize("config,expected", [
    (None, ("a family with children on a trip", "suitable for children")),
    ({"poi.travellers": "two friends", "poi.children_ages": "9-12", "poi.travel_style": "staying at a hotel"},
     ("two friends staying at a hotel", "suitable for kids ages 9-12"))])
def test_discovery_prompt_says_who_travels_and_how(config, expected):
    """The travel dashboard showed "a few miles from your Airstream"."""
    asked = []
    llm = SimpleNamespace(complete=lambda query, timeout, system: asked.append(system) or "(none)")
    ConfigurablePOIProvider(config=config)._get_llm_suggestions(
        28.5, -81.3, "museum", DEFAULT_CATEGORIES["museum"], 5, llm=llm)
    who_and_how, for_whom = expected
    assert f"helping {who_and_how}. They are staying near" in asked[0]
    assert f"({for_whom})" in asked[0]


class TestTownPostCheck:
    def _prov(self, geocoder=None):
        prov = _provider(geocoding_provider=geocoder)
        prov.set_location_context("Brindle County, Vermont")
        return prov

    def test_dunmore_dropped_for_quarry_city_address(self):
        poi = {"name": "Heron Nature Barn",
               "address": "Heron Nature Barn, Carver Junction, Quarry City, Ridge County, Vermont"}
        desc = "The Heron Nature Barn in Dunmore offers wetland exhibits and trails."
        assert self._prov()._foreign_town(desc, poi) == "Dunmore"

    def test_matching_town_kept(self):
        poi = {"name": "Heron Nature Barn",
               "address": "Heron Nature Barn, Carver Junction, Quarry City, Ridge County, Vermont"}
        desc = "A nature preserve in Quarry City with boardwalk trails and exhibits."
        assert self._prov()._foreign_town(desc, poi) is None

    def test_calder_dropped_for_brindle_memory_tile(self):
        poi = {"name": "Example Lake Resort", "town": "Brindle, Vermont"}
        desc = "Example Lake Resort near Calder has a chairlift and lakeside cabins."
        assert self._prov()._foreign_town(desc, poi) == "Calder"

    def test_lenient_on_county_vs_city(self):
        poi = {"name": "Pinwheel", "address": "Pinwheel, Farrow, Denby County, Vermont"}
        desc = "A classic amusement park a short drive from Alder Bend City."
        # "Alder Bend City" vs "Denby County" — all words absent → flagged ...
        assert self._prov()._foreign_town(desc, poi) == "Alder Bend City"
        # ... but "Alder Bend County" in the address lets it through.
        poi["address"] = "Pinwheel, Alder Bend County, Vermont"
        assert self._prov()._foreign_town(desc, poi) is None

    def test_the_disney_park_a_place_is_in_is_not_a_foreign_town(self):
        # In Animal Kingdom; its address only says Bay Lake.
        poi = {"name": "Yak & Yeti", "town": "Bay Lake, Florida",
               "lat": 28.3582, "lon": -81.5905}
        check = self._prov()._foreign_town
        assert check("A restaurant in Disney's Animal Kingdom with Asian food.", poi) is None
        assert check("A restaurant in Walt Disney World with Asian food.", poi) is None
        assert check("A restaurant in Magic Kingdom with Asian food.", poi) == "Magic Kingdom"

    def test_landforms_states_months_ignored(self):
        poi = {"name": "Loon Lake", "address": "Loon Lake, Ridge County, Vermont"}
        desc = ("Set high in the Kestrel Mountains, the lake is busiest in July. "
                "It is a favourite in Vermont and across the United States, "
                "reached from Fallow Valley via a scenic byway.")
        assert self._prov()._foreign_town(desc, poi) is None

    def test_phrase_stops_at_sentence_boundary(self):
        # Live 2026-10-18: "in Brindle County. It ..." was captured as the
        # phrase "Brindle County. It" and judged on the stray "It".
        cands = ConfigurablePOIProvider._town_candidates(
            "Ostrich lives in Brindle County. It is a large bird. Visit in Dunmore.")
        assert [c[0] for c in cands] == ["Dunmore"]

    def test_hyphenated_adjective_is_not_a_town(self):
        # Live 2026-10-23: "a Nickelodeon-themed arcade" flagged 'Nickelodeon-themed'.
        cands = ConfigurablePOIProvider._town_candidates(
            "Step in Nickelodeon-themed fun at this arcade in Hollis.")
        assert [c[0] for c in cands] == ["Hollis"]

    def test_no_town_named_is_fine(self):
        poi = {"name": "Tornado"}
        assert self._prov()._foreign_town("A singletrack bike trail popular with locals.", poi) is None

    def test_reverse_geocodes_addressless_poi_once(self):
        geo = _Geocoder({}, town="Tannerville, Vermont")
        prov = self._prov(geo)
        poi = {"name": "Tornado", "lat": 44.23, "lon": -72.74}
        desc = "Tornado is a local bar in Brindle, Vermont known for burgers."
        assert prov._foreign_town(desc, poi) == "Brindle"
        assert poi["town"] == "Tannerville, Vermont"
        assert geo.reverse_calls == 1
        # Second check reuses the stored town.
        assert prov._foreign_town("A bar in Tannerville.", poi) is None
        assert geo.reverse_calls == 1

    def test_nearby_town_accepted_by_distance(self, capsys):
        # Reverse geocode only yields the county; the named town is 5 mi away.
        geo = _Geocoder({"Quarry City, Vermont": _hit(44.20, -72.70, "place", "city")},
                        town="Ridge County, Vermont")
        prov = self._prov(geo)
        poi = {"name": "Alden 1974 Harvest Fair Museum", "lat": 44.25, "lon": -72.76}
        desc = "This museum in Quarry City celebrates the 1974 Harvest Fair."
        assert prov._foreign_town(desc, poi) is None
        assert geo.queries == ["Quarry City, Vermont"]
        assert "accepted" in capsys.readouterr().out

    def test_far_town_still_foreign(self):
        geo = _Geocoder({"Marlow, Vermont": _hit(44.90, -72.60, "place", "city")},
                        town="Alder Bend City, Vermont")
        prov = self._prov(geo)
        poi = {"name": "Fenwick Zoo", "lat": 44.52, "lon": -72.90}
        assert prov._foreign_town("A zoo in Marlow with a train.", poi) == "Marlow"

    def test_town_lookup_matching_a_business_does_not_count(self):
        geo = _Geocoder({"Dunmore, Vermont": _hit(44.25, -72.76, "amenity", "restaurant")},
                        town="Ridge County, Vermont")
        prov = self._prov(geo)
        poi = {"name": "Some Trail", "lat": 44.25, "lon": -72.76}
        assert prov._foreign_town("A trail in Dunmore.", poi) == "Dunmore"

    def test_own_name_and_region_count_as_known(self):
        poi = {"name": "Brindle Valley Golf"}
        desc = "Located in Brindle, this public course sits in Brindle Valley."
        assert self._prov()._foreign_town(desc, poi) is None


class TestExpanderIntegration:
    def _pois(self):
        return [
            {"name": "Heron Nature Barn", "category": "museum",
             "address": "Heron Nature Barn, Quarry City, Ridge County, Vermont",
             "description": "nature center"},
            {"name": "Tornado", "category": "outdoor", "osm_tag": "route=bicycle",
             "description": "trail"},
            {"name": "Riverside Park", "category": "outdoor", "description": ""},
        ]

    def test_foreign_town_drops_description_keeps_old(self, capsys):
        llm = _ScriptedLLM([{
            "0": "The Heron Nature Barn in Dunmore offers exhibits and trails.",
            "1": "",
            "2": "A quiet town park with a playground and picnic tables.",
        }])
        prov = _provider(description_expander_llm=llm)
        prov.set_location_context("Brindle County, Vermont")
        pois = self._pois()
        prov._expand_batch_with_llm(pois)
        assert pois[0]["description"] == "nature center"
        assert "description_source" not in pois[0]
        # Empty answer = keep existing, no name-fallback leakage.
        assert pois[1]["description"] == "trail"
        assert "description_source" not in pois[1]
        assert pois[2]["description_source"] == "ai"
        log = capsys.readouterr().out
        assert "Dropped description for Heron Nature Barn: names 'Dunmore'" in log
        assert "1 declined" in log

    def test_prompt_carries_facts_and_guard(self):
        llm = _ScriptedLLM([{}])
        prov = _provider(description_expander_llm=llm)
        prov._expand_batch_with_llm(self._pois())
        system = llm.calls[0][1]["system"]
        assert "map type: route=bicycle" in system
        assert "address: Heron Nature Barn, Quarry City" in system
        assert "do not name a town, city, landmark" in system
        assert 'return an empty string ""' in system
        assert llm.calls[0][1].get("web_search") is None  # chain config decides


class TestDriveFilterLog:
    def test_summary_line_names_dropped_pois(self, capsys):
        class Routing:
            # Like OSRMProvider: survivors come back as annotated COPIES,
            # the dropped ones are untouched.
            def filter_by_drive_time(self, lat, lon, pois, limit, fallback_speed_mph=55.0):
                out = []
                for p in pois:
                    if p["_min"] <= limit:
                        c = dict(p)
                        c["drive_time_minutes"] = p["_min"]
                        out.append(c)
                return out

        prov = _provider(routing_provider=Routing())
        pois = [{"name": "Near Park", "_min": 10, "distance_miles": 4.0},
                {"name": "Far Zoo", "_min": 70, "distance_miles": 38.2},
                {"name": "Farther Aquarium", "_min": 95, "distance_miles": 61.0}]
        out = prov._filter_by_drive_time(pois, 44.3, -72.6, max_minutes=45)
        assert [p["name"] for p in out] == ["Near Park"]
        log = capsys.readouterr().out
        assert "drive filter (max 45 min): kept 1 of 3, dropped: Far Zoo (38 mi), Farther Aquarium (61 mi)" in log


class TestNeverBlank:
    def _prov(self, llm):
        prov = _provider(description_expander_llm=llm)
        prov.set_location_context("Brindle County, Vermont")
        return prov

    def test_empty_answer_with_existing_description_is_kept(self, capsys):
        llm = _ScriptedLLM([{"0": ""}])
        pois = [{"name": "Tornado", "category": "outdoor", "description": "trail"}]
        self._prov(llm)._expand_batch_with_llm(pois)
        assert pois[0]["description"] == "trail"
        assert len(llm.calls) == 1
        assert "1 declined" in capsys.readouterr().out

    def test_empty_answer_without_description_retries_by_type(self, capsys):
        llm = _ScriptedLLM([{"0": "", "1": "Wood-fired pies and salads."},
                            {"0": "A casual Mexican restaurant with a family-friendly menu."}])
        pois = [{"name": "Benny Marco's", "category": "restaurant", "osm_type": "restaurant",
                 "cuisine": "mexican", "address": "Carver Junction, Quarry City, Vermont",
                 "description": ""},
                {"name": "MOD Pizza", "category": "restaurant", "description": ""}]
        self._prov(llm)._expand_batch_with_llm(pois)
        assert pois[0]["description"].startswith("A casual Mexican restaurant")
        assert pois[0]["description_source"] == "ai"
        assert pois[1]["description"] == "Wood-fired pies and salads."
        assert len(llm.calls) == 2
        retry_system = llm.calls[1][1]["system"]
        assert "[0] Benny Marco's" in retry_system and "MOD Pizza" not in retry_system
        assert "Do not name any town" in retry_system
        assert "retrying by map type" in capsys.readouterr().out

    def test_still_empty_after_retry_is_dropped(self, capsys):
        llm = _ScriptedLLM([{"0": ""}, {"0": ""}])
        prov = self._prov(llm)
        pois = [{"name": "MOD Pizza", "category": "restaurant", "description": ""}]
        prov._expand_batch_with_llm(pois)
        assert pois[0]["_llm_refused"] is True
        assert "dropping" in capsys.readouterr().out
        # _enrich_pois removes it from the final list.
        prov._discovery_providers = []
        assert prov._enrich_pois(pois, 44.3, -72.6) == []

    def test_unmatched_id_without_description_also_retried(self):
        llm = _ScriptedLLM([{"1": "Described."}, {"0": "A public park with open lawns."}])
        pois = [{"name": "Example Park", "category": "kids", "description": ""},
                {"name": "Other", "category": "kids", "description": ""}]
        self._prov(llm)._expand_batch_with_llm(pois)
        assert pois[0]["description"] == "A public park with open lawns."
        assert pois[1]["description"] == "Described."

    def test_failed_call_falls_back_to_template(self):
        llm = _ScriptedLLM([None, None, None])
        pois = [{"name": "MOD Pizza", "category": "restaurant", "osm_type": "fast_food",
                 "address": "MOD Pizza, Main Street, Quarry City, Ridge County, Vermont, United States",
                 "description": ""}]
        self._prov(llm)._expand_batch_with_llm(pois)
        assert pois[0]["description"] == "Fast food in Quarry City, Ridge County."
        assert pois[0]["description_source"] == "template"

    def test_retry_description_still_guarded(self):
        # Meta-text and a foreign town in the retry answer are not accepted.
        llm = _ScriptedLLM([{"0": ""}, {"0": "A diner in Dunmore, near the search center."}])
        prov = self._prov(llm)
        pois = [{"name": "Som Diner", "category": "restaurant",
                 "address": "Som Diner, Brindle, Brindle County, Vermont", "description": ""}]
        prov._expand_batch_with_llm(pois)
        assert pois[0].get("_llm_refused") is True

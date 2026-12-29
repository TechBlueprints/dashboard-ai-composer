"""Grounded POI discovery must recover places from a markdown chat answer.

Under OpenWebUI's RAG template the model answers as prose about half the
time (40 of 78 grounded calls, 2026-10-17 on the kiosk). The parser turns
that into place dicts; discovery wires them through the same loop as a JSON
answer; the geocoder uses the model's address as a hint.
"""

from unittest.mock import MagicMock

from providers.poi.place_parser import parse_place_markdown, parse_place_response
from providers.poi.configurable import ConfigurablePOIProvider
from providers.poi.family_friendly import FamilyFriendlyPOIProvider


# Real production shape (2026-10-17): intro sentence, bold section headers,
# "*   **Name**:" bullets with nested "*Address:*" sub-bullets, [n] citations.
PROD_MARKDOWN = """\
Based on the provided search results, here are the best family-friendly restaurants near Brindle, Vermont [1][3].

**In Brindle (Immediate Area)**

*   **Barnaby's Grill**: A family-owned comfort food restaurant located in a scenic canyon. It features scratch-made entrées [1].
    *   *Address:* 17 Barnaby Lane, Brindle, VT
*   **Red Barn Creamery**: A family-owned ice cream shop perfect for a sweet treat.
    *   *Address:* Brindle, VT

**Nearby (Marlow / Quarry City)**

*   **The Copper Skillet** — Known for burgers and shakes [2, 4]. Kids eat free on Tuesdays.
    *   *Source:* [Yelp](https://www.yelp.com/biz/copper-skillet)
    *   *Hours:* 11am-9pm
*   **Note**: Hours vary seasonally, so call ahead.

Let me know if you'd like more options!
"""

# The format the system prompt now asks for.
REQUESTED_MARKDOWN = """\
- **Upper Tamarack Beaver Pond Trail** — A short family hike with a view of the beaver lodge. Benches at the top. Address: Upper Tamarack State Park, Brindle, VT. Source: https://stateparks.example/parks/upper-tamarack/
- **Pinwheel** — Vermont's big amusement park with rides for every age. Address: 9 N Pinwheel Dr, Farrow, VT. Source: <https://www.pinwheelpark.example/>
- **Brindle County Fairgrounds** — Hosts the county fair every August with a rodeo and livestock shows. Source: https://brindlecounty.example/fair
"""

JSON_ARRAY = """```json
[
  {"name": "Barnaby's Grill", "lat": 43.88, "lon": -72.22, "description": "Scratch-made comfort food in a canyon [1].", "source": "https://barnabysgrill.example", "image_url": ""},
  {"name": "Red Barn Creamery", "lat": 43.88, "lon": -72.22, "description": "Family ice cream shop.", "source": "", "image_url": ""}
]
```"""


class TestMarkdownParser:
    def test_production_shape(self):
        places = parse_place_markdown(PROD_MARKDOWN)
        names = [p["name"] for p in places]
        assert names == ["Barnaby's Grill", "Red Barn Creamery", "The Copper Skillet"]

        barnabys = places[0]
        assert barnabys["address"] == "17 Barnaby Lane, Brindle, VT"
        assert "[1]" not in barnabys["description"]
        assert barnabys["description"].startswith("A family-owned comfort food restaurant")
        assert barnabys["description"].endswith("scratch-made entrées.")

        assert places[1]["address"] == "Brindle, VT"

        platter = places[2]
        assert platter["source"] == "https://www.yelp.com/biz/copper-skillet"
        assert platter["description"] == "Known for burgers and shakes. Kids eat free on Tuesdays."
        assert "Hours" not in platter["description"]
        assert "address" not in platter

    def test_headers_intro_and_notes_ignored(self):
        places = parse_place_markdown(PROD_MARKDOWN)
        for p in places:
            assert "In Brindle" not in p["name"]
            assert p["name"].lower() != "note"
            assert "search results" not in p["description"]

    def test_requested_format(self):
        places = parse_place_markdown(REQUESTED_MARKDOWN)
        assert [p["name"] for p in places] == [
            "Upper Tamarack Beaver Pond Trail", "Pinwheel", "Brindle County Fairgrounds"]
        trail, pinwheel, fair = places
        assert trail["address"] == "Upper Tamarack State Park, Brindle, VT"
        assert trail["source"] == "https://stateparks.example/parks/upper-tamarack/"
        assert trail["description"] == (
            "A short family hike with a view of the beaver lodge. Benches at the top.")
        assert pinwheel["address"] == "9 N Pinwheel Dr, Farrow, VT"
        assert pinwheel["source"] == "https://www.pinwheelpark.example/"
        assert "address" not in fair
        assert fair["source"] == "https://brindlecounty.example/fair"
        assert fair["description"].endswith("livestock shows.")

    def test_dash_bullets_with_colon_and_link_names(self):
        text = (
            "## Picks\n"
            "- **[Marlow Nature Center](https://marlownaturecenter.example)**: 152 acres of trails and a raptor exhibit.\n"
            "- [**Junction Depot**](https://junctiondepot.example) - Railroad and clock museums under one roof.\n"
            "- Fort Bellamy — Pioneer-era fort replica with canoe rentals.\n"
            "1. **Pinwheel**: Amusement park.\n"
        )
        places = parse_place_markdown(text)
        assert [p["name"] for p in places] == [
            "Marlow Nature Center", "Junction Depot", "Fort Bellamy", "Pinwheel"]
        assert places[0]["source"] == "https://marlownaturecenter.example"
        assert places[0]["description"] == "152 acres of trails and a raptor exhibit."
        assert places[1]["source"] == "https://junctiondepot.example"
        assert places[2]["description"].startswith("Pioneer-era fort")

    def test_duplicates_collapsed_and_plain_prose_skipped(self):
        text = (
            "- **Pinwheel**: Big park.\n"
            "- **Pinwheel** — Same park again.\n"
            "- This bullet is just a sentence about the area and names nothing.\n"
        )
        places = parse_place_markdown(text)
        assert [p["name"] for p in places] == ["Pinwheel"]

    def test_empty_and_none_marker(self):
        assert parse_place_markdown("") == []
        assert parse_place_markdown("(none)") == []
        assert parse_place_response("(none)") == ([], "none")


class TestResponseDispatch:
    def test_json_array_still_parses(self):
        places, fmt = parse_place_response(JSON_ARRAY)
        assert fmt == "json"
        assert [p["name"] for p in places] == ["Barnaby's Grill", "Red Barn Creamery"]
        assert places[0]["source"] == "https://barnabysgrill.example"
        assert places[0]["description"] == "Scratch-made comfort food in a canyon."
        assert places[0]["lat"] == 43.88
        assert "source" not in places[1]

    def test_dict_wrapped_json(self):
        places, fmt = parse_place_response('{"places": [{"name": "Pinwheel", "description": "Rides."}]}')
        assert fmt == "json"
        assert places[0]["name"] == "Pinwheel"

    def test_empty_json_array(self):
        assert parse_place_response("[]") == ([], "json")

    def test_markdown_dispatch(self):
        places, fmt = parse_place_response(PROD_MARKDOWN)
        assert fmt == "markdown"
        assert len(places) == 3

    def test_think_block_stripped(self):
        text = "<think>reasoning...</think>\n- **Pinwheel** — Rides. Source: https://pinwheelpark.example"
        places, fmt = parse_place_response(text)
        assert fmt == "markdown"
        assert places[0]["name"] == "Pinwheel"


def _provider(**kw):
    return ConfigurablePOIProvider(config=None, secrets=None, **kw)


class TestDiscoveryWiring:
    def test_markdown_answer_yields_pois(self):
        llm = MagicMock()
        llm.complete.return_value = PROD_MARKDOWN
        p = _provider()
        p.set_location_context("Brindle, Vermont")
        pois = p._get_llm_suggestions(43.90, -72.20, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm)
        assert [x["name"] for x in pois] == [
            "Barnaby's Grill", "Red Barn Creamery", "The Copper Skillet"]
        barnabys = pois[0]
        assert barnabys["source"] == "llm"
        assert barnabys["coords_ai_generated"] is True
        assert barnabys["llm_address"] == "17 Barnaby Lane, Brindle, VT"
        assert barnabys["description_ai_generated"] is True
        assert pois[2]["llm_source_url"] == "https://www.yelp.com/biz/copper-skillet"
        assert pois[2]["source_url"] == "https://www.yelp.com/biz/copper-skillet"
        assert "llm_address" not in pois[2]

        # The user turn stays a short search query; rules live in system.
        args, kwargs = llm.complete.call_args
        assert args[0].startswith("family friendly ")
        assert "near Brindle, Vermont" in args[0]
        assert "one bullet per place" in kwargs["system"]
        assert "image_url" not in kwargs["system"]
        assert '"lat"' not in kwargs["system"]

    def test_json_answer_still_yields_pois(self):
        llm = MagicMock()
        llm.complete.return_value = JSON_ARRAY
        p = _provider()
        pois = p._get_llm_suggestions(43.90, -72.20, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm)
        assert [x["name"] for x in pois] == ["Barnaby's Grill", "Red Barn Creamery"]
        assert pois[0]["llm_hint_lat"] == 43.88
        assert pois[0]["coords_ai_generated"] is True

    def test_refusal_item_dropped(self):
        llm = MagicMock()
        llm.complete.return_value = (
            "- **Pinwheel** — Rides.\n"
            "- **Mystery Spot** — I'm sorry, I cannot provide a description for this location.\n")
        p = _provider()
        pois = p._get_llm_suggestions(43.90, -72.20, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm)
        assert [x["name"] for x in pois] == ["Pinwheel"]

    def test_unparseable_answer_is_empty(self):
        llm = MagicMock()
        llm.complete.return_value = "I couldn't find anything relevant in the search results."
        p = _provider()
        assert p._get_llm_suggestions(43.90, -72.20, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm) == []
        llm.complete.return_value = None
        assert p._get_llm_suggestions(43.90, -72.20, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm) == []


class FakeGeocoder:
    """Answers only the queries in ``table``; records every query asked."""

    def __init__(self, table):
        self.table = table
        self.queries = []

    def geocode(self, query, near_lat=None, near_lon=None):
        self.queries.append(query)
        return self.table.get(query)


class TestGeocodeAddressHint:
    CENTER = (43.90, -72.20)

    def test_address_resolves_name_that_geocodes_to_nothing(self):
        hit = {"lat": 44.02, "lon": -72.35, "formatted_address": "Upper Tamarack State Park, Brindle, VT 05050"}
        geo = FakeGeocoder({"Upper Tamarack Beaver Pond Trail, Upper Tamarack State Park, Brindle, VT": hit})
        p = _provider(geocoding_provider=geo)
        p.set_location_context("Brindle County, Vermont")
        poi = {"name": "Upper Tamarack Beaver Pond Trail", "source": "llm",
               "coords_ai_generated": True,
               "llm_address": "Upper Tamarack State Park, Brindle, VT"}
        out = p._geocode_pois([poi], *self.CENTER)
        assert len(out) == 1
        assert out[0]["lat"] == 44.02 and out[0]["geocoded"] is True
        assert out[0]["address"] == hit["formatted_address"]
        # Address query came first; the bare name was never needed.
        assert geo.queries == ["Upper Tamarack Beaver Pond Trail, Upper Tamarack State Park, Brindle, VT"]

    def test_street_address_alone_is_tried_before_bare_name(self):
        hit = {"lat": 43.89, "lon": -72.18}
        geo = FakeGeocoder({"17 Barnaby Lane, Brindle, VT": hit})
        p = _provider(geocoding_provider=geo)
        poi = {"name": "Barnabys Grill & Bakery", "source": "llm",
               "coords_ai_generated": True,
               "llm_address": "17 Barnaby Lane, Brindle, VT"}
        out = p._geocode_pois([poi], *self.CENTER)
        assert len(out) == 1 and out[0]["lat"] == 43.89
        assert geo.queries == ["Barnabys Grill & Bakery, 17 Barnaby Lane, Brindle, VT",
                               "17 Barnaby Lane, Brindle, VT"]

    def test_site_address_alone_places_a_trail_at_its_park(self):
        # Nominatim-only chain (production): "<trail>, <park>, <town>" finds
        # nothing, but the park itself geocodes — use it rather than dropping.
        park = {"lat": 44.02, "lon": -72.35}
        geo = FakeGeocoder({"Upper Tamarack State Park, Brindle, VT": park})
        p = _provider(geocoding_provider=geo)
        poi = {"name": "Upper Tamarack Beaver Pond Trail", "source": "llm",
               "coords_ai_generated": True,
               "llm_address": "Upper Tamarack State Park, Brindle, VT"}
        out = p._geocode_pois([poi], *self.CENTER)
        assert len(out) == 1 and out[0]["lat"] == 44.02
        assert geo.queries == [
            "Upper Tamarack Beaver Pond Trail, Upper Tamarack State Park, Brindle, VT",
            "Upper Tamarack State Park, Brindle, VT"]

    def test_town_only_address_falls_back_to_bare_name(self):
        hit = {"lat": 43.89, "lon": -72.18}
        geo = FakeGeocoder({"Red Barn Creamery": hit})
        p = _provider(geocoding_provider=geo)
        poi = {"name": "Red Barn Creamery", "source": "llm",
               "coords_ai_generated": True, "llm_address": "Brindle, VT"}
        out = p._geocode_pois([poi], *self.CENTER)
        assert len(out) == 1 and out[0]["lat"] == 43.89
        # "Brindle, VT" has no house number, so it is not tried on its own.
        assert geo.queries == ["Red Barn Creamery, Brindle, VT", "Red Barn Creamery"]

    def test_far_away_address_hit_is_not_trusted(self):
        far = {"lat": 34.05, "lon": -118.24}  # Los Angeles
        geo = FakeGeocoder({"Pinwheel, 9 N Pinwheel Dr, Farrow, VT": far})
        p = _provider(geocoding_provider=geo)
        poi = {"name": "Pinwheel", "source": "llm", "coords_ai_generated": True,
               "llm_address": "9 N Pinwheel Dr, Farrow, VT"}
        out = p._geocode_pois([poi], *self.CENTER)
        assert out == []  # nothing else resolved → dropped as unverifiable
        assert "Pinwheel" in geo.queries

    def test_no_address_keeps_old_behaviour(self):
        hit = {"lat": 43.89, "lon": -72.18}
        geo = FakeGeocoder({"Pinwheel": hit})
        p = _provider(geocoding_provider=geo)
        poi = {"name": "Pinwheel", "source": "llm", "coords_ai_generated": True}
        out = p._geocode_pois([poi], *self.CENTER)
        assert len(out) == 1
        assert geo.queries == ["Pinwheel"]


class TestUngroundedRetries:
    def test_expander_retries_once_on_none(self):
        llm = MagicMock()
        llm.complete_json.side_effect = [None, {"0": "A lovely canyon diner with scratch-made pies."}]
        p = _provider(description_expander_llm=llm)
        pois = [{"name": "Barnaby's Grill", "category": "restaurant", "description": ""}]
        p._expand_batch_with_llm(pois)
        assert llm.complete_json.call_count == 2
        assert pois[0]["description"].startswith("A lovely canyon diner")
        assert pois[0]["description_source"] == "ai"

    def test_expander_retries_once_on_non_dict(self):
        llm = MagicMock()
        llm.complete_json.side_effect = [[], {"0": "Described."}]
        p = _provider(description_expander_llm=llm)
        pois = [{"name": "X", "category": "restaurant", "description": ""}]
        p._expand_batch_with_llm(pois)
        assert llm.complete_json.call_count == 2
        assert pois[0]["description"] == "Described."

    def test_expander_gives_up_after_second_failure(self):
        # Two failed batch calls, then the type-level retry also fails:
        # the tile still never ships blank (template line).
        llm = MagicMock()
        llm.complete_json.side_effect = [None, None, None]
        p = _provider(description_expander_llm=llm)
        pois = [{"name": "X", "category": "restaurant", "description": ""}]
        p._expand_batch_with_llm(pois)
        assert llm.complete_json.call_count == 3
        assert pois[0]["description"] == "Restaurant."
        assert pois[0]["description_source"] == "template"

    def test_expander_no_retry_on_success(self):
        llm = MagicMock()
        llm.complete_json.return_value = {"0": "Described."}
        p = _provider(description_expander_llm=llm)
        pois = [{"name": "X", "category": "restaurant", "description": ""}]
        p._expand_batch_with_llm(pois)
        assert llm.complete_json.call_count == 1

    def test_family_filter_wrong_shape_not_retried(self):
        # Per-index contract (2026-10-18): a list-shaped answer is invalid,
        # not retried; the batch is kept after the blocklist safety net.
        llm = MagicMock()
        llm.complete_json.side_effect = [[], {"0": "approve"}]
        f = FamilyFriendlyPOIProvider(MagicMock(), llm_provider=llm)
        pois = [{"name": "Pinwheel"}, {"name": "Centerfolds"}]
        out = f._filter_with_llm(pois)
        assert llm.complete_json.call_count == 1
        assert [p["name"] for p in out] == ["Pinwheel"]  # blocklist caught the club

    def test_family_filter_unindexed_dict_approves_everything(self):
        llm = MagicMock()
        llm.complete_json.side_effect = [{"answer": "No."}, {"0": "exclude"}]
        f = FamilyFriendlyPOIProvider(MagicMock(), llm_provider=llm)
        out = f._filter_with_llm([{"name": "Pinwheel"}])
        assert llm.complete_json.call_count == 1
        assert [p["name"] for p in out] == ["Pinwheel"]

    def test_family_filter_falls_back_to_blocklist_after_two_failures(self):
        llm = MagicMock()
        llm.complete_json.side_effect = [None, None]
        f = FamilyFriendlyPOIProvider(MagicMock(), llm_provider=llm)
        pois = [{"name": "Pinwheel"}, {"name": "Spearmint Rhino Strip Club"}]
        out = f._filter_with_llm(pois)
        assert llm.complete_json.call_count == 2
        # Blocklist still ran: the strip club is gone, the park stays.
        assert [p["name"] for p in out] == ["Pinwheel"]

    def test_family_filter_no_retry_on_success(self):
        llm = MagicMock()
        llm.complete_json.return_value = {"0": "approve"}
        f = FamilyFriendlyPOIProvider(MagicMock(), llm_provider=llm)
        f._filter_with_llm([{"name": "Pinwheel"}])
        assert llm.complete_json.call_count == 1


# Second production shape (old prompt, "unique" category, 2026-10-17): the
# place name as a bold line of its own, then a paragraph with the address
# written into the prose, and a trailing caveat paragraph.
HEADING_PARAGRAPH_MARKDOWN = """\
Based on the search results, here are the family-friendly unique local attractions near Brindle, Vermont:

**The Brindle Maze**
Located at 88 N Quarry Rd, Brindle, Vermont, this agritourism experience is hosted on a century-old family dairy farm [2]. It features a ten-acre corn maze with three trails [3].

**Brindle Railroad Depot**
Situated at 6 Depot St, Brindle, Vermont, this historic site serves as the Brindle Historical Society and a welcome center [2].
The building houses exhibits on the valley's railroad [6].

**Riverside Park**
While primarily a park, Riverside Park at 12 River Rd, Brindle, Vermont, offers reservable "Pavilions" for family gatherings [4].

Please note that other locations mentioned in the search results, such as the Brindle County Library, may not fit the criteria [6].
"""


class TestHeadingParagraphShape:
    def test_places_recovered_with_inline_addresses(self):
        places, fmt = parse_place_response(HEADING_PARAGRAPH_MARKDOWN)
        assert fmt == "markdown"
        assert [p["name"] for p in places] == [
            "The Brindle Maze", "Brindle Railroad Depot", "Riverside Park"]
        assert places[0]["address"] == "88 N Quarry Rd, Brindle, Vermont"
        assert places[1]["address"] == "6 Depot St, Brindle, Vermont"
        assert places[2]["address"] == "12 River Rd, Brindle, Vermont"
        # Both lines of the depot paragraph, citations gone.
        assert places[1]["description"].endswith("valley's railroad.")
        assert "[2]" not in places[1]["description"]
        # The caveat paragraph after the blank line is not glued onto the park.
        assert "Please note" not in places[2]["description"]
        assert "Brindle County Library" not in " ".join(p["name"] for p in places)

    def test_section_headers_followed_by_bullets_are_not_places(self):
        text = (
            "**In Brindle**\n"
            "- **Pinwheel** — Rides.\n"
            "### Nearby Options\n"
            "- **Junction Depot** — Museums.\n"
        )
        assert [p["name"] for p in parse_place_markdown(text)] == ["Pinwheel", "Junction Depot"]

    def test_section_heading_followed_by_prose_is_not_a_place(self):
        text = (
            "## Recommendations\n"
            "Here is what I found for families near Brindle.\n\n"
            "**Pinwheel**\n"
            "A big amusement park in Farrow.\n"
        )
        assert [p["name"] for p in parse_place_markdown(text)] == ["Pinwheel"]


class TestCitationOnlySource:
    def test_source_citation_number_leaves_no_url_and_clean_description(self):
        text = ("- **Giant's Table** — A trio of rock formations with dramatic arches. "
                "Address: Brindle, Vermont. Source: [8]\n"
                "- **The Brindle Maze** — Corn mazes and a pumpkin patch. "
                "Address: 88 N Quarry Rd, Brindle, VT 05050. "
                "Source: http://www.brindlemaze.example/ [2] [3] [7]\n")
        places = parse_place_markdown(text)
        assert "source" not in places[0]
        assert places[0]["description"] == "A trio of rock formations with dramatic arches."
        assert places[0]["address"] == "Brindle, Vermont"
        assert places[1]["source"] == "http://www.brindlemaze.example/"
        assert places[1]["address"] == "88 N Quarry Rd, Brindle, VT 05050"
        assert places[1]["description"] == "Corn mazes and a pumpkin patch."


# OpenWebUI returns the search results it grounded on; the model often
# cites them by RAG id ("Source: [8]") instead of pasting the URL. Shape of
# ``OpenWebUIProvider.last_sources`` (live probe 2026-10-17).
SOURCES = [
    {"id": 1, "url": "https://exa.ai/library/places?q=1", "title": "Exa Places"},
    {"id": 2, "url": "https://coffeeguide.example/guides/larkfield-vt", "title": "12 Best Coffee Shops"},
    {"id": 3, "url": "https://www.yelp.com/search?find_desc=Coffee+Shop&find_loc=Larkfield", "title": "Yelp"},
    {"id": 4, "url": "https://maps.apple.com/place?place-id=I0000000000000001", "title": "Apple Maps"},
    {"id": 8, "url": "https://larkfieldgarage.example/", "title": "Larkfield Garage"},
]

CITED_MARKDOWN = """\
- **Unwind Coffee Larkfield** — A highly-rated coffee shop at 47 S Main St with breakfast burritos. Source: [1]
- **Larkfield Garage Company** — Soda fountain and sandwiches in a restored garage [2][8].
    *   *Source:* [4]
- **Larkfield Coffee Roasters** — Roasts on site; the patio is kid-friendly [9][3].
- **Flourbird** — Donuts and fried chicken. Source: https://flourbird.example [2]
- **Warm Muffin Cafe** — Breakfast spot on Main Street with no citation at all.
"""


class TestCitationResolution:
    def test_citations_captured_without_sources(self):
        places = parse_place_markdown(CITED_MARKDOWN)
        by_name = {p["name"]: p for p in places}
        assert by_name["Unwind Coffee Larkfield"]["citations"] == [1]
        assert "source" not in by_name["Unwind Coffee Larkfield"]
        # Sub-bullet Source: id first, then the prose markers.
        assert by_name["Larkfield Garage Company"]["citations"] == [4, 2, 8]
        assert by_name["Larkfield Coffee Roasters"]["citations"] == [9, 3]
        assert by_name["Flourbird"]["citations"] == [2]
        assert by_name["Flourbird"]["source"] == "https://flourbird.example"
        assert "citations" not in by_name["Warm Muffin Cafe"]
        # The markers never reach the displayed text.
        for p in places:
            assert "[" not in p["description"], p
            assert "Source" not in p["description"], p

    def test_source_field_citation_resolves_to_url(self):
        places, fmt = parse_place_response(CITED_MARKDOWN, sources=SOURCES)
        assert fmt == "markdown"
        by_name = {p["name"]: p for p in places}
        assert by_name["Unwind Coffee Larkfield"]["source"] == SOURCES[0]["url"]
        assert by_name["Unwind Coffee Larkfield"]["description"] == (
            "A highly-rated coffee shop at 47 S Main St with breakfast burritos.")

    def test_sub_bullet_source_id_wins_over_prose_markers(self):
        places, _ = parse_place_response(CITED_MARKDOWN, sources=SOURCES)
        by_name = {p["name"]: p for p in places}
        assert by_name["Larkfield Garage Company"]["source"] == "https://maps.apple.com/place?place-id=I0000000000000001"

    def test_unknown_id_falls_through_to_next_cited_id(self):
        places, _ = parse_place_response(CITED_MARKDOWN, sources=SOURCES)
        by_name = {p["name"]: p for p in places}
        # [9] is not in the sources list; [3] is.
        assert by_name["Larkfield Coffee Roasters"]["source"] == SOURCES[2]["url"]

    def test_explicit_url_and_uncited_place_untouched(self):
        places, _ = parse_place_response(CITED_MARKDOWN, sources=SOURCES)
        by_name = {p["name"]: p for p in places}
        assert by_name["Flourbird"]["source"] == "https://flourbird.example"
        assert "source" not in by_name["Warm Muffin Cafe"]

    def test_no_sources_leaves_source_empty(self):
        places, _ = parse_place_response(CITED_MARKDOWN)
        assert "source" not in places[0]
        places, _ = parse_place_response(CITED_MARKDOWN, sources=[])
        assert "source" not in places[0]

    def test_plain_url_list_is_numbered_from_one(self):
        urls = ["https://one.example", "https://two.example"]
        text = "- **A** — Thing [2].\n- **B** — Other [1].\n- **C** — Nope [3].\n"
        places, _ = parse_place_response(text, sources=urls)
        assert [p.get("source") for p in places] == [urls[1], urls[0], None]

    def test_ids_in_source_field_only_when_directly_after_label(self):
        text = "- **A** — Great place. Source: see the article [2] for details [5].\n"
        places = parse_place_markdown(text)
        # Nothing directly after "Source:", so the ids are prose markers,
        # still usable, in order of appearance.
        assert places[0]["citations"] == [2, 5]

    def test_json_answer_citation_resolves(self):
        text = ('[{"name": "Larkfield Garage Company", "description": "Soda fountain [2].", "source": "[8]"},'
                ' {"name": "Flourbird", "description": "Donuts.", "source": "https://flourbird.example"}]')
        places, fmt = parse_place_response(text, sources=SOURCES)
        assert fmt == "json"
        assert places[0]["citations"] == [8, 2]
        assert places[0]["source"] == "https://larkfieldgarage.example/"
        assert places[1]["source"] == "https://flourbird.example"
        assert "citations" not in places[1]

    def test_resolve_citations_returns_count(self):
        from providers.poi.place_parser import resolve_citations
        places = [{"name": "A", "citations": [1]}, {"name": "B", "citations": [7]},
                  {"name": "C", "source": "https://c.example", "citations": [1]}]
        assert resolve_citations(places, SOURCES) == 1
        assert places[0]["source"] == SOURCES[0]["url"]
        assert "source" not in places[1]
        assert places[2]["source"] == "https://c.example"


# Live probe 2026-10-17: the model stamped every search result on every
# bullet ("Address: 18 S Main St, Larkfield [1] [2] [3] [4] [5] [6] [7] [8]"), so
# first-mapped-id gave all 26 restaurants source [1]. With titles/snippets on
# the sources, the cited page that actually names the place should win.
MULTI_SOURCES = [
    {"id": 1, "url": "https://www.tripadvisor.com/Restaurants-Larkfield", "title": "THE 10 BEST Restaurants in Larkfield",
     "snippet": "Quesadilla Caravan, Pasta Ray's and more."},
    {"id": 2, "url": "https://hanksstopandeat.example/", "title": "Hank's Stop & Eat | Larkfield's oldest diner",
     "snippet": "Burgers and shakes since 1948."},
    {"id": 3, "url": "https://www.yelp.com/biz/larkfield-diner", "title": "Larkfield Diner - Yelp",
     "snippet": "Green chile and sweet potato fries at 18 S Main St."},
    {"id": 4, "url": "https://maps.apple.com/place?x=1", "title": "", "snippet": ""},
]

MULTI_MARKDOWN = """\
- **Larkfield Diner** — Classic diner fare. Address: 18 S Main St, Larkfield [1] [2] [3] [4]
- **Hank's Stop N' Eat** — Historic burger stand [1] [2] [3] [4].
- **Quesadilla Caravan** — Food truck downtown [2] [4] [1].
- **Pasta Ray's** — Italian on Main [4] [1].
- **Thai Garden** — Curries near the river [4] [3] [2] [1].
"""


class TestMultiCitationResolution:
    def test_multi_id_bullet_resolves_to_source_naming_the_place(self):
        places, _ = parse_place_response(MULTI_MARKDOWN, sources=MULTI_SOURCES)
        by_name = {p["name"]: p for p in places}
        # [1] came first, but [3]'s title names the place.
        assert by_name["Larkfield Diner"]["source"] == MULTI_SOURCES[2]["url"]
        # Snippet match counts too ([1] lists it; nothing in the title).
        assert by_name["Quesadilla Caravan"]["source"] == MULTI_SOURCES[0]["url"]
        assert by_name["Pasta Ray's"]["source"] == MULTI_SOURCES[0]["url"]

    def test_punctuation_tolerant_name_match(self):
        places, _ = parse_place_response(MULTI_MARKDOWN, sources=MULTI_SOURCES)
        by_name = {p["name"]: p for p in places}
        # "Hank's Stop N' Eat" (model) vs "Hank's Stop & Eat" (page title).
        assert by_name["Hank's Stop N' Eat"]["source"] == MULTI_SOURCES[1]["url"]

    def test_no_match_falls_back_to_first_mapped_id(self):
        places, _ = parse_place_response(MULTI_MARKDOWN, sources=MULTI_SOURCES)
        by_name = {p["name"]: p for p in places}
        assert by_name["Thai Garden"]["source"] == MULTI_SOURCES[3]["url"]

    def test_single_cited_id_ignores_name_matching(self):
        from providers.poi.place_parser import resolve_citations
        # [1]'s snippet names Larkfield Diner, but the place only cited [4].
        places = [{"name": "Larkfield Diner", "citations": [4]}]
        assert resolve_citations(places, MULTI_SOURCES) == 1
        assert places[0]["source"] == MULTI_SOURCES[3]["url"]

    def test_unmapped_ids_skipped_before_matching(self):
        from providers.poi.place_parser import resolve_citations
        places = [{"name": "Larkfield Diner", "citations": [9, 1, 3]},
                  {"name": "Nowhere Cafe", "citations": [9, 7]}]
        assert resolve_citations(places, MULTI_SOURCES) == 1
        assert places[0]["source"] == MULTI_SOURCES[2]["url"]
        assert "source" not in places[1]

    def test_sources_without_title_or_snippet_keep_old_behaviour(self):
        from providers.poi.place_parser import resolve_citations
        bare = [{"id": 1, "url": "https://one.example"}, {"id": 2, "url": "https://two.example"}]
        places = [{"name": "Larkfield Diner", "citations": [2, 1]}]
        assert resolve_citations(places, bare) == 1
        assert places[0]["source"] == "https://two.example"
        urls = ["https://one.example", "https://two.example"]
        places = [{"name": "Larkfield Diner", "citations": [2, 1]}]
        resolve_citations(places, urls)
        assert places[0]["source"] == "https://two.example"

    def test_whole_name_must_appear(self):
        from providers.poi.place_parser import resolve_citations
        # "Diner" alone in [1] is not a match for "Sunset Diner".
        places = [{"name": "Sunset Diner", "citations": [2, 1, 3]}]
        resolve_citations(places, MULTI_SOURCES)
        assert places[0]["source"] == MULTI_SOURCES[1]["url"]


class TestDiscoveryCitationWiring:
    def test_llm_last_sources_fill_source_url(self):
        llm = MagicMock()
        llm.complete.return_value = CITED_MARKDOWN
        llm.last_sources = SOURCES
        p = _provider()
        pois = p._get_llm_suggestions(44.35, -72.40, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm)
        by_name = {x["name"]: x for x in pois}
        unwind = by_name["Unwind Coffee Larkfield"]
        assert unwind["llm_source_url"] == SOURCES[0]["url"]
        assert unwind["source_url"] == SOURCES[0]["url"]
        assert by_name["Larkfield Garage Company"]["source_url"] == SOURCES[3]["url"]
        assert by_name["Flourbird"]["source_url"] == "https://flourbird.example"
        assert by_name["Warm Muffin Cafe"]["source_url"] == ""
        assert "citations" not in unwind  # parser bookkeeping stays out of the POI

    def test_llm_without_sources_attribute_still_works(self):
        llm = MagicMock(spec=["complete"])  # no last_sources at all
        llm.complete.return_value = CITED_MARKDOWN
        p = _provider()
        pois = p._get_llm_suggestions(44.35, -72.40, "restaurant",
                                      p._categories["restaurant"], 10, llm=llm)
        assert pois[0]["source_url"] == ""
        assert pois[0]["llm_source_url"] == ""

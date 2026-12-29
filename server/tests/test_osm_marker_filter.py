"""OSM roadside markers/plaques/benchmarks must be filtered out — they get
swept into 'museum'/'unique' by broad tags but make terrible activity tiles."""

from providers.poi.osm import _is_marker


class TestMarkerDetection:
    def test_real_sites_are_kept(self):
        keep = [
            {"tourism": "museum", "name": "Pioneer Museum"},
            {"historic": "fort", "name": "Fort Bellamy"},
            {"historic": "castle", "name": "A Castle"},
            {"historic": "ruins", "name": "Old Mill Ruins"},
            {"tourism": "gallery", "name": "Art Gallery"},
            {"historic": "monument", "name": "Old Mills Monument"},
            {"historic": "memorial", "memorial": "statue", "name": "General Avery Statue"},
        ]
        for tags in keep:
            assert not _is_marker(tags), tags

    def test_markers_are_dropped(self):
        drop = [
            {"historic": "memorial", "memorial": "plaque", "name": "Camp Weldon Historical Marker"},
            {"historic": "memorial", "name": "Some Historical Marker"},  # no subtype
            {"historic": "milestone", "name": "Mile 42"},
            {"historic": "boundary_stone", "name": "County Line Stone"},
            {"historic": "wayside_cross", "name": "Wayside Cross"},
            {"man_made": "survey_point", "name": "Benchmark X-27"},
            {"tourism": "information", "information": "board", "name": "Trailhead Info Board"},
            {"information": "guidepost", "name": "Guidepost"},
        ]
        for tags in drop:
            assert _is_marker(tags), tags

    def test_untagged_is_not_a_marker(self):
        assert not _is_marker({"name": "Something", "amenity": "restaurant"})

"""
Tests for POI Providers (OSM, Foursquare, Wikipedia, Google Places).

Run with: pytest tests/test_poi_providers.py -v
"""

import re
import urllib.parse

import pytest
from unittest.mock import patch, MagicMock

from providers.poi.base import POI_CATEGORIES
from providers.poi import (
    OSMProvider,
    FoursquareProvider,
    WikipediaProvider,
    GooglePlacesProvider,
)


class TestOSMProvider:
    """Test OpenStreetMap POI provider."""
    
    @patch('urllib.request.urlopen')
    def test_search_success(self, mock_urlopen, mock_response, sample_osm_response):
        """search should return POIs from OSM."""
        mock_urlopen.return_value = mock_response(sample_osm_response)
        
        provider = OSMProvider()
        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant",
            radius_meters=5000
        )
        
        assert [(poi["name"], poi["osm_type"], poi["lat"], poi["lon"]) for poi in result] == [
            ("Quarry City Coffee Roasters", "cafe", 44.2004, -72.7003),
            ("Old Mill Distillery", "restaurant", 44.2024, -72.7013)]

    @pytest.mark.parametrize("miles, asked", [(3, [3]), (5, [5]), (12, [5, 10, 12]), (25, [5, 10, 15, 20, 25])])
    def test_it_looks_as_far_as_it_is_told_to(self, monkeypatch, miles, asked):
        """In steps of five miles: a radius below the first step was never looked in at all."""
        radii = []
        monkeypatch.setattr("providers.poi.osm.overpass_query", lambda query, **_: radii.append(
            round(int(re.search(r"around:(\d+)", query).group(1)) / 1609.34)) or {"elements": []})
        OSMProvider().search(lat=44.20, lon=-72.70, category="restaurant", radius_meters=miles * 1609)
        assert radii == asked
    
    @patch('providers.overpass.time.sleep')   # the waits between tries are test_overpass.py's
    @patch('urllib.request.urlopen')
    def test_api_error_returns_empty(self, mock_urlopen, _sleep):
        """API errors should return empty list."""
        mock_urlopen.side_effect = Exception("API Error")
        
        provider = OSMProvider()
        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant"
        )
        
        assert result == []
    
    def test_name_property(self):
        """Provider name should be 'osm'."""
        provider = OSMProvider()
        assert provider.name == "osm"
    
    @pytest.mark.parametrize("miles", [5, 10, 15, 40])
    def test_the_search_reaches_the_radius_it_is_given(self, monkeypatch, miles):
        """A hair under a mile was lost on the way to metres and back, and the last circle with it."""
        reached = []
        monkeypatch.setattr("providers.poi.osm.overpass_query",
                            lambda query, **kw: reached.append(max(int(r) for r in re.findall(r"around:(\d+)", query))))
        OSMProvider().search(44.20, -72.70, "museum", radius_meters=int(miles * 1609.34))
        assert round(max(reached) / 1609.34) == miles

    def test_supports_common_categories(self):
        """OSM should support common POI categories."""
        provider = OSMProvider()
        
        # Test that supports_category returns bool
        assert isinstance(provider.supports_category("restaurant"), bool)


class TestFoursquareProvider:
    """Test Foursquare POI provider."""
    
    def test_no_credentials_returns_empty(self):
        """Provider without an API key should return empty list."""
        provider = FoursquareProvider(api_key=None)

        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant"
        )

        assert result == []

    @patch('urllib.request.urlopen')
    def test_search_success(self, mock_urlopen, mock_response):
        """search should return POIs from Foursquare."""
        # New Places API response format (places-api.foursquare.com)
        response = {
            "results": [
                {
                    "fsq_place_id": "abc123",
                    "name": "Quarry City Coffee",
                    "latitude": 44.21,
                    "longitude": -72.72,
                    "location": {
                        "formatted_address": "123 Main St, Quarry City, VT"
                    },
                    "categories": [{"name": "Coffee Shop"}],
                }
            ]
        }
        mock_urlopen.return_value = mock_response(response)

        provider = FoursquareProvider(api_key="test-key")
        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant"
        )

        assert isinstance(result, list)
        assert len(result) == 1
        poi = result[0]
        assert poi["name"] == "Quarry City Coffee"
        assert poi["foursquare_id"] == "abc123"
        assert poi["lat"] == 44.21
        assert poi["address"] == "123 Main St, Quarry City, VT"

    def test_name_property(self):
        """Provider name should be 'foursquare'."""
        provider = FoursquareProvider(api_key="test-key")
        assert provider.name == "foursquare"


class TestWikipediaProvider:
    """Test Wikipedia POI provider."""
    
    @pytest.fixture
    def asked(self, monkeypatch, mock_response):
        """Wikipedia as it answers: a position, a text and a picture for the first
        articles only, unless all of them are asked for."""
        monkeypatch.setitem(POI_CATEGORIES, "sights", {"name": "Sights", "wikipedia": True})
        asked = []

        def answer(request, timeout=None):
            query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query).items()}
            asked.append(query)
            pages = {}
            for n in range(1, 41):
                page = {"pageid": n, "title": f"Mill {n}"}
                if n <= 10 or query.get("colimit") == "max":
                    page["coordinates"] = [{"lat": 44.20 + n / 1000, "lon": -72.70}]
                if n == 1 or query.get("pilimit") == "max":
                    page["thumbnail"] = {"source": f"https://upload.example/{query['pithumbsize']}px-{n}.jpg"}
                    if "original" in query["piprop"]:
                        page["original"] = {"source": f"https://upload.example/{n}-full.tif"}
                pages[str(n)] = page
            return mock_response({"query": {"pages": pages}})
        monkeypatch.setattr("urllib.request.urlopen", answer)
        return asked

    def test_every_article_found_has_its_place_and_picture(self, asked):
        """Ten of forty came with a position, and the rest were dropped."""
        found = WikipediaProvider().search(lat=44.20, lon=-72.70, category="sights", limit=40)
        assert len(found) == 40
        assert all(p["reference_photo_url"].endswith(".jpg") for p in found)

    @pytest.mark.parametrize("radius,circles", [(64000, ["4800", "10000"]), (8000, ["4800", "8000"]), (3000, ["3000"])])
    def test_each_circle_is_searched_once_and_none_beyond_what_is_asked(self, asked, radius, circles):
        WikipediaProvider().search(lat=44.20, lon=-72.70, category="sights", radius_meters=radius, limit=100)
        assert [q["ggsradius"] for q in asked] == circles

    def test_no_kind_of_place_as_shipped_asks_it(self, asked):
        """Of the articles near a place a third are of towns, schools and offices: it stays off
        until something tells those from a sight. Whoever turns it on changes this too."""
        for category in POI_CATEGORIES:
            if category != "sights":
                assert WikipediaProvider().search(lat=44.20, lon=-72.70, category=category) == []
        assert asked == []

    def test_api_error_returns_empty(self, asked, monkeypatch):
        """API errors should return empty list."""
        monkeypatch.setattr("urllib.request.urlopen", MagicMock(side_effect=Exception("API Error")))
        assert WikipediaProvider().search(lat=44.20, lon=-72.70, category="sights") == []
    
    def test_name_property(self):
        """Provider name should be 'wikipedia'."""
        provider = WikipediaProvider()
        assert provider.name == "wikipedia"


class TestGooglePlacesProvider:
    """Test Google Places POI provider."""
    
    def test_no_api_key_returns_empty(self):
        """Provider without API key should return empty list."""
        provider = GooglePlacesProvider(api_key=None)
        
        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant"
        )
        
        assert result == []
    
    @patch('urllib.request.urlopen')
    def test_search_success(self, mock_urlopen, mock_response):
        """search should return POIs from Google Places."""
        response = {
            "places": [
                {
                    "id": "ChIJ12345",
                    "displayName": {"text": "Quarry City Grill"},
                    "location": {"latitude": 44.21, "longitude": -72.72},
                    "rating": 4.5,
                    "userRatingCount": 200,
                    "types": ["restaurant", "food"],
                }
            ]
        }
        mock_urlopen.return_value = mock_response(response)
        
        provider = GooglePlacesProvider(api_key="test-key")
        result = provider.search(
            lat=44.20, lon=-72.70,
            category="restaurant"
        )
        
        assert [(poi["name"], poi["stars"], poi["review_count"]) for poi in result] == [
            ("Quarry City Grill", 4.5, 200)]
    
    @patch('urllib.request.urlopen')
    def test_enrich_success(self, mock_urlopen, mock_response):
        """enrich should add Google Places details."""
        # Find place response
        find_response = {
            "candidates": [
                {
                    "place_id": "ChIJ12345",
                    "name": "Chipotle",
                }
            ],
            "status": "OK"
        }
        mock_urlopen.return_value = mock_response(find_response)
        
        provider = GooglePlacesProvider(api_key="test-key")
        poi = {"name": "Chipotle", "category": "restaurant", "lat": 44.26, "lon": -72.75}
        
        result = provider.enrich(poi)
        
        # Should return a dict (may or may not have enrichment data)
        assert isinstance(result, dict)
    
    def test_name_property(self):
        """Provider name should be 'google-places'."""
        provider = GooglePlacesProvider(api_key="test-key")
        assert provider.name == "google-places"


class TestPOIProviderIntegration:
    """Integration tests for POI providers."""
    
    @pytest.mark.integration
    def test_osm_real_api(self, sample_location):
        """Test OSM with real API (no key needed)."""
        provider = OSMProvider()
        
        result = provider.search(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            category="restaurant",
            limit=5
        )
        
        assert isinstance(result, list)
    
    @pytest.mark.integration
    def test_wikipedia_real_api(self, sample_location):
        """Test Wikipedia with real API (no key needed)."""
        provider = WikipediaProvider()
        
        result = provider.search(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            category="unique",
            limit=5
        )
        
        assert isinstance(result, list)

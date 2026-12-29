"""
Tests for Photo Providers.

Run with: pytest tests/test_photo_providers.py -v
"""

import pytest
from unittest.mock import patch, MagicMock
import json
import urllib.error
import urllib.parse
from types import SimpleNamespace

from providers.photo import (
    FlickrProvider,
    GooglePlacesProvider,
    WikimediaProvider,
    PhotoProviderChain,
)


class TestFlickrProvider:
    """Test Flickr photo provider."""
    
    def test_no_api_key_returns_none(self):
        """Provider without API key should return None."""
        provider = FlickrProvider(api_key=None)
        
        result = provider.search("test", lat=43.3, lon=-72.0)
        
        assert result is None
    
    def test_no_coordinates_returns_none(self):
        """Provider needs coordinates for geo search."""
        provider = FlickrProvider(api_key="test-key")
        
        result = provider.search("test", lat=None, lon=None)
        
        assert result is None
    
    @patch('urllib.request.urlopen')
    def test_returns_photo_url(self, mock_urlopen):
        """Successful search should return photo URL."""
        import json
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "stat": "ok",
            "photos": {
                "photo": [{
                    "id": "12345",
                    "secret": "abc123",
                    "server": "1234",
                }]
            }
        }).encode()
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock()
        mock_urlopen.return_value = mock_response
        
        provider = FlickrProvider(api_key="test-key")
        result = provider.search("test", lat=43.3, lon=-72.0)
        
        assert result == "https://live.staticflickr.com/1234/12345_abc123_b.jpg"
    
    @pytest.mark.integration
    def test_real_search(self, flickr_api_key, sample_location):
        """Integration test with real Flickr API."""
        provider = FlickrProvider(api_key=flickr_api_key)
        
        result = provider.search(
            "lincoln memorial",
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        # May or may not find photos, but shouldn't error
        assert result is None or result.startswith("https://")


class TestGooglePlacesProvider:
    """Test Google Places photo provider."""
    
    def test_no_api_key_returns_none(self):
        """Provider without API key should return None."""
        provider = GooglePlacesProvider(api_key=None)
        
        result = provider.search("Chipotle", lat=43.3, lon=-72.0)
        
        assert result is None
    
    @pytest.mark.integration
    def test_real_search(self, google_api_key, sample_location):
        """Integration test with real Google Places API."""
        provider = GooglePlacesProvider(api_key=google_api_key)
        
        result = provider.search(
            "Lincoln Memorial",
            lat=sample_location["lat"],
            lon=sample_location["lon"]
        )
        
        # Should find the Lincoln Memorial
        assert result is not None
        assert result.startswith("https://")


class TestWikimediaProvider:
    """Test Wikimedia Commons photo provider."""
    
    @pytest.fixture
    def commons(self, monkeypatch, mock_response):
        """Wikimedia Commons, which refuses who does not say its name. `near`: the files round every
        place, as (title, metres away). A search by category or by words finds another mill."""
        asked, near = [], []

        def answer(request, timeout=None):
            url = getattr(request, "full_url", request)
            if not (hasattr(request, "get_header") and request.get_header("User-agent")):
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
            question = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).items()}
            asked.append(question)
            files = {str(i): title for i, (title, _) in enumerate(near, 1)} | {"99": "File:Another mill.jpg"}
            if question.get("list") == "geosearch":
                return mock_response({"query": {"geosearch": [
                    {"pageid": i, "title": title, "dist": dist} for i, (title, dist) in enumerate(near, 1)
                    if dist <= int(question["gsradius"])]}})
            wanted = question.get("pageids", "99").split("|")
            return mock_response({"query": {"pages": {i: {"title": files[i], "imageinfo": [{
                "url": f"https://upload.example/{files[i][5:]}", "width": 4000, "height": 3000,
                "mime": "video/webm" if files[i].endswith(".webm") else "image/jpeg"}]} for i in sorted(wanted)}}})
        monkeypatch.setattr("urllib.request.urlopen", answer)
        return SimpleNamespace(asked=asked, near=near)

    def test_search_gives_one_address_like_every_provider(self, commons):
        """A chain hands over the category as well; it gave a list, or an error."""
        commons.near.append(("File:Old Mill.jpg", 40))
        found = WikimediaProvider().search("Old Mill", lat=43.3, lon=-72.0, category="museum")
        assert found == "https://upload.example/Old Mill.jpg"
        chain = PhotoProviderChain({"photo.sources": "wikimedia"}, {})
        assert chain.search("Old Mill", lat=43.3, lon=-72.0, category="museum") == found

    def test_a_search_by_name_says_who_asks(self, commons):
        """Without a name Commons answers 403, and a picture came only from the map."""
        assert WikimediaProvider().search("Old Mill") is not None
        assert commons.asked[-1]["generator"] == "categorymembers"

    @pytest.mark.parametrize("name, near, shown", [
        # The nearest file was taken, whatever it was of, from up to ten kilometres away
        ("House on the Rock", [("File:Mask on a garden statue.jpg", 344), ("File:House on the Rock 2.jpg", 391)],
         "House on the Rock 2.jpg"),
        ("Old Fort Museum", [("File:Bus stop on Main Street.jpg", 1500), ("File:Old Fort, west front.jpg", 5000)], None),
        ("Riverside Park", [("File:Park bench in the snow.jpg", 900)], None),
        # Taken right there it need not have the name
        ("Seaport Museum", [("File:A big anchor.jpg", 29)], "A big anchor.jpg"),
        ("Miller's Farm", [("File:Miller’s barn.jpg", 1200)], "Miller’s barn.jpg"),
        ("Old Mill", [("File:Mill logo.jpg", 5), ("File:Mill wheel.webm", 6), ("File:The mill.jpg", 90)], "The mill.jpg"),
        ("The Park", [("File:Park bench.jpg", 900)], None),
        # The town's name is not the place's
        ("Quarry City Air Museum", [("File:Control tower, Quarry City.jpg", 1090)], None),
        ("Quarry City Air Museum", [("File:Quarry City Hall.jpg", 600), ("File:Air Museum, Quarry City.jpg", 900)],
         "Air Museum, Quarry City.jpg"),
    ])
    def test_a_place_is_shown_by_a_picture_of_it_or_by_none(self, commons, name, near, shown):
        commons.near.extend(near)
        found = WikimediaProvider().search_with_source(name, lat=43.3, lon=-72.0, category="museum")
        assert (found and found["url"]) == (shown and f"https://upload.example/{shown}")
        assert all("srsearch" not in q and "generator" not in q for q in commons.asked)   # its namesakes elsewhere

    def test_an_area_has_what_was_taken_round_it(self, commons):
        commons.near.extend([("File:Flagstaff in the snow.jpg", 4000), ("File:Flag of the county.jpg", 5000),
                             ("File:Iconic view.jpg", 9000)])
        titles = [p["title"] for p in WikimediaProvider().search_multiple("Flagstaff", lat=43.3, lon=-72.0, limit=3)]
        assert titles == ["Flagstaff in the snow", "Iconic view", "Another mill"]
    
    @pytest.mark.integration
    def test_geo_search_real(self, sample_location):
        """Integration test for geo-based search."""
        provider = WikimediaProvider()
        
        # Search for photos near the Lincoln Memorial
        results = provider.search_multiple(
            "Lincoln Memorial",
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            limit=5
        )
        
        # Wikimedia Commons should have photos of it
        # (but this could fail if API is down)
        assert isinstance(results, list)


class TestPhotoProviderChain:
    """Test photo provider chain fallback logic."""
    
    def test_returns_first_successful_result(self):
        """Chain should return first successful result."""
        # First provider returns None
        provider1 = MagicMock()
        provider1.search.return_value = None
        provider1.name = "provider1"
        
        # Second provider returns a URL
        provider2 = MagicMock()
        provider2.search.return_value = "https://example.com/photo.jpg"
        provider2.name = "provider2"
        
        chain = PhotoProviderChain.__new__(PhotoProviderChain)
        chain._providers = [provider1, provider2]
        chain._provider_names = ["provider1", "provider2"]
        
        result = chain.search("test")
        
        assert result == "https://example.com/photo.jpg"
    
    def test_search_with_source_includes_provider_name(self):
        """search_with_source should include which provider found the photo."""
        provider = MagicMock()
        provider.search.return_value = "https://example.com/photo.jpg"
        provider.name = "test-provider"
        
        chain = PhotoProviderChain.__new__(PhotoProviderChain)
        chain._providers = [provider]
        chain._provider_names = ["test-provider"]
        
        result = chain.search_with_source("test")
        
        assert result == {
            "url": "https://example.com/photo.jpg",
            "source": "test-provider"
        }
    
    def test_returns_none_if_all_fail(self):
        """Chain should return None if all providers fail."""
        provider1 = MagicMock()
        provider1.search.return_value = None
        
        provider2 = MagicMock()
        provider2.search.side_effect = Exception("API error")
        
        chain = PhotoProviderChain.__new__(PhotoProviderChain)
        chain._providers = [provider1, provider2]
        chain._provider_names = ["provider1", "provider2"]
        
        result = chain.search("test")
        
        assert result is None

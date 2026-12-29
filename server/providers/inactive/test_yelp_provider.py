"""
Tests for Yelp POI Provider.

Run with: pytest tests/test_yelp_provider.py -v
"""

import pytest
from unittest.mock import patch, MagicMock
import json

from providers.poi.yelp import YelpProvider


class TestYelpCategoryValidation:
    """Test the category validation logic."""
    
    def test_restaurant_categories_accepted(self):
        """Restaurant-type Yelp categories should be accepted for restaurant POIs."""
        provider = YelpProvider(api_key="test")
        
        yelp_categories = [
            {"alias": "mexican", "title": "Mexican"},
            {"alias": "restaurants", "title": "Restaurants"},
        ]
        
        assert provider._is_category_match(yelp_categories, "restaurant") is True
    
    def test_realtor_rejected_for_restaurant(self):
        """Realtor categories should be rejected for restaurant POIs."""
        provider = YelpProvider(api_key="test")
        
        # Various non-restaurant business types
        yelp_categories = [
            {"alias": "realestate", "title": "Real Estate"},
        ]
        
        assert provider._is_category_match(yelp_categories, "restaurant") is False
    
    def test_lawyers_rejected_for_restaurant(self):
        """Lawyer categories should be rejected for restaurant POIs."""
        provider = YelpProvider(api_key="test")
        
        yelp_categories = [
            {"alias": "lawyers", "title": "Lawyers"},
        ]
        
        assert provider._is_category_match(yelp_categories, "restaurant") is False
    
    def test_unknown_category_allows_anything(self):
        """Categories without validation rules should allow any Yelp category."""
        provider = YelpProvider(api_key="test")
        
        yelp_categories = [
            {"alias": "plumbers", "title": "Plumbers"},
        ]
        
        # "outdoor" has no validation rules, so anything goes
        assert provider._is_category_match(yelp_categories, "outdoor") is True
    
    def test_partial_match_works(self):
        """Partial category matches should work (e.g., 'tradamerican' contains 'american')."""
        provider = YelpProvider(api_key="test")
        
        yelp_categories = [
            {"alias": "tradamerican", "title": "Traditional American"},
        ]
        
        assert provider._is_category_match(yelp_categories, "restaurant") is True
    
    def test_kids_categories(self):
        """Kids activity categories should be validated correctly."""
        provider = YelpProvider(api_key="test")
        
        valid = [{"alias": "arcades", "title": "Arcades"}]
        invalid = [{"alias": "lawyers", "title": "Lawyers"}]
        
        assert provider._is_category_match(valid, "kids") is True
        assert provider._is_category_match(invalid, "kids") is False


class TestYelpEnrichment:
    """Test the enrichment logic with mocked API calls."""
    
    @patch('urllib.request.urlopen')
    def test_enrich_skips_wrong_category(self, mock_urlopen):
        """Enrichment should skip businesses that don't match the POI category."""
        # Mock Yelp API response with a realtor
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "businesses": [{
                "name": "Example Realty",
                "rating": 5.0,
                "review_count": 10,
                "image_url": "https://example.com/realty.jpg",
                "categories": [{"alias": "realestate", "title": "Real Estate"}],
                "location": {"display_address": ["123 Main St"]},
            }]
        }).encode()
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock()
        mock_urlopen.return_value = mock_response
        
        provider = YelpProvider(api_key="test-key")
        poi = {
            "name": "Example Realty",
            "category": "restaurant",
            "lat": 44.27,
            "lon": -72.77,
        }
        
        result = provider.enrich(poi)
        
        # Should NOT have Yelp data because category doesn't match
        assert "yelp_image_url" not in result
        assert "stars" not in result
    
    @patch('urllib.request.urlopen')
    def test_enrich_accepts_matching_category(self, mock_urlopen):
        """Enrichment should work when business category matches POI category."""
        mock_response = MagicMock()
        mock_response.read.return_value = json.dumps({
            "businesses": [{
                "name": "Chipotle Mexican Grill",
                "rating": 3.5,
                "review_count": 200,
                "image_url": "https://example.com/chipotle.jpg",
                "id": "chipotle-123",
                "categories": [
                    {"alias": "mexican", "title": "Mexican"},
                    {"alias": "fastfood", "title": "Fast Food"},
                ],
                "location": {"display_address": ["456 Oak Ave"]},
            }]
        }).encode()
        mock_response.__enter__ = lambda s: s
        mock_response.__exit__ = MagicMock()
        mock_urlopen.return_value = mock_response
        
        provider = YelpProvider(api_key="test-key")
        poi = {
            "name": "Chipotle",
            "category": "restaurant",
            "lat": 44.26,
            "lon": -72.75,
        }
        
        result = provider.enrich(poi)
        
        # Should have Yelp data
        assert result.get("yelp_image_url") == "https://example.com/chipotle.jpg"
        assert result.get("stars") == 3.5
        assert result.get("review_count") == 200
        assert result.get("yelp_id") == "chipotle-123"


class TestYelpIntegration:
    """Integration tests that call the real Yelp API.
    
    These tests are skipped if Yelp API key is not configured.
    Run with: pytest tests/test_yelp_provider.py -v -k integration
    """
    
    @pytest.mark.integration
    def test_search_real_restaurants(self, yelp_api_key, sample_location):
        """Test searching for real restaurants near a location."""
        provider = YelpProvider(api_key=yelp_api_key)
        
        results = provider.search(
            lat=sample_location["lat"],
            lon=sample_location["lon"],
            category="restaurant",
            limit=5,
        )
        
        assert len(results) > 0
        assert all(r.get("name") for r in results)
        assert all(r.get("lat") for r in results)
    
    @pytest.mark.integration
    def test_enrich_real_restaurant(self, yelp_api_key, sample_poi):
        """Test enriching a real restaurant with Yelp data."""
        provider = YelpProvider(api_key=yelp_api_key)
        
        result = provider.enrich(sample_poi)
        
        # Chipotle should be found and enriched
        assert result.get("stars") is not None or result.get("review_count") is not None
    
    @pytest.mark.integration
    def test_realtor_not_enriched(self, yelp_api_key):
        """Verify a realtor is not enriched as a restaurant."""
        provider = YelpProvider(api_key=yelp_api_key)
        
        poi = {
            "name": "Example Realty",
            "category": "restaurant",
            "lat": 44.28,
            "lon": -72.77,
        }
        
        result = provider.enrich(poi)
        
        # Should NOT have Yelp enrichment
        assert result.get("yelp_image_url") is None
        assert result.get("yelp_id") is None

"""Photos of a place, by its name and position.

The factory builds them from [photo] in dashboard.conf. The chain asks its
sources in order until one has a picture:

    [photo]
    provider = photo-chain
    sources = flickr, wikimedia, unsplash
"""

from .base import BasePhotoProvider, PhotoProviderChain
from .flickr import FlickrProvider
from .wikimedia import WikimediaPhotoProvider as WikimediaProvider
from .unsplash import UnsplashProvider
from .google_places import GooglePlacesProvider
from .yelp import YelpPhotoProvider

__all__ = [
    "BasePhotoProvider",
    "PhotoProviderChain",
    "FlickrProvider",
    "WikimediaProvider",
    "UnsplashProvider",
    "GooglePlacesProvider",
    "YelpPhotoProvider",
]

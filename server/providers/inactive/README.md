# Inactive providers

Providers that have been unwired from the registry and config but kept for
reference in case they're reactivated later. Nothing in this folder is
imported by the server or collected by pytest (pytest only collects from
`server/tests/`).

## yelp_poi.py (was `providers/poi/yelp.py`)

Retired 2026-07-03. The Yelp Fusion API ended its free tier — every request
returns `TRIAL_EXPIRED` and the cheapest paid plan was $229/mo. The API key
itself was still valid.

`test_yelp_provider.py` came from `server/tests/` and depended on the
`sample_yelp_business` / `sample_yelp_search_response` fixtures that were
removed from `tests/conftest.py` at the same time (see git history).

To reactivate:
1. `git mv` the file back to `providers/poi/yelp.py`
2. Restore the `yelp` entries in `providers/poi/__init__.py` and
   `providers/registry.py` (class mapping + `yelp.key` secret mapping)
3. Add `yelp` to `[poi] sources` and `[enrichment] sources` in your
   deployment's `dashboard.conf`
4. Put `yelp.key` in the box's `/etc/dashboard/secrets.conf`, and a line for
   it in `docs/secrets.conf.example` (a test compares that file with the code)

Note: `providers/photo/yelp.py` (YelpPhotoProvider) is still active — it makes
no API calls, it only reads `yelp_image_url` values already present in cached
POI data.

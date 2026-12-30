# Testing

About 1,300 tests, in three kinds:

| Kind | What it does | Needs |
|---|---|---|
| Unit | Everything outside is a stand-in | Nothing |
| `integration` | Asks the real service, to see that it still answers as we think | The internet; for most, a key |
| `system` | Asks a whole provider, and can record the answer | The internet; for most, a key |

## Running them

```bash
cd server
python3 -m venv .venv
.venv/bin/pip install -r requirements-test.txt

# Nothing outside is asked: about two minutes
.venv/bin/python -m pytest -k "not integration and not system"

# One file, one class, one test
.venv/bin/python -m pytest tests/test_weather_providers.py
.venv/bin/python -m pytest tests/test_weather_providers.py::TestOpenMeteoProvider

# The real services. A test whose key is not in the file is skipped
DASHBOARD_SECRETS_FILE=/path/to/secrets.conf .venv/bin/python -m pytest -k "integration or system"

# Circle signs in to a family's account, so it is skipped unless asked for
CIRCLE_LIVE_TEST=1 DASHBOARD_SECRETS_FILE=/path/to/secrets.conf \
    .venv/bin/python -m pytest tests/test_smarthome_providers.py -k integration
```

`pytest` with no `-k` also runs the `integration` and `system` tests that need no key: OpenStreetMap,
Wikipedia, Wikimedia, Open-Meteo and OSRM are asked for real.

Python 3.10 or newer. The page's own functions have tests as well, for Node 22.18 or newer; its types are
checked in `npm run build`:

```bash
node --test "frontend/tests/*.test.ts"
```

## What some of them guard

| File | What it notices |
|---|---|
| `test_docs_match_the_code.py` | A setting, a key, an address or a file that the guides name and the code does not have, and the other way round |
| `test_deploy_script.py` | `deploy.sh` against a folder that stands in for a host: a refused nginx site, a server that dies |
| `test_example_deployment.py` | The deployment in `examples/` no longer working |
| `test_server_requests.py` | What a request from the network can and cannot do |
| `test_feed_cards.py` | A feed with a field its card does not name, or without a card. Every other test that makes a feed is held to its card too (`conftest.py`) |
| `test_inference_labels.py` | A provider, feed or pane that does not say whether it needs a model |
| `test_pane_catalog.py` | A pane in the catalogue that the page does not have, or the reverse |
| `test_no_undefined_names.py` | A name that is used and never defined |

## Writing one

A provider's test replaces the one call to the outside:

```python
from unittest.mock import patch

class TestMyProvider:
    def test_without_a_key_it_has_nothing(self):
        assert MyProvider(api_key=None).search("x") is None

    @patch("urllib.request.urlopen")
    def test_reads_the_answer(self, urlopen, mock_response):
        urlopen.return_value = mock_response({"items": [{"name": "A lake"}]})
        assert MyProvider(api_key="k").search("x")[0]["name"] == "A lake"

    @patch("urllib.request.urlopen", side_effect=OSError("no route to host"))
    def test_a_silent_service_is_nothing_to_show(self, urlopen):
        assert MyProvider(api_key="k").search("x") is None
```

Several calls in a row take a list: `urlopen.side_effect = [mock_response(first), mock_response(second)]`.

- `tests/conftest.py` has the common pieces: `mock_response`, `mock_secrets`, `mock_config`, one place
  (`sample_location`), and `real_secrets`, which skips the test when there is no secrets file.
- Mark a test that asks a real service with `@pytest.mark.integration`, or `@pytest.mark.system` in
  `test_system_providers.py`.
- Use made-up names, addresses from `192.0.2.0/24`, and a public place for a position. Never a home, and
  never where somebody was or will be.

## Recording a real answer

```bash
RECORD_FIXTURES=1 DASHBOARD_SECRETS_FILE=/path/to/secrets.conf .venv/bin/python -m pytest -k system
```

writes each answer to `tests/fixtures/recorded/`. They are real: a position, a child's courses, a router's
address. git ignores the folder. Take the person out before one goes anywhere else.

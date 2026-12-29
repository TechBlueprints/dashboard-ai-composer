"""The example deployment a newcomer copies (examples/deployment) holds
together: its host line names a config, the config names its layouts, and
the layouts pass the same check a server makes."""

import configparser
import json
import os

import pytest

from providers.layout import catalog as catalog_mod
from providers.layout.schema import validate_layout

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
EXAMPLE = os.path.join(REPO, "examples", "deployment")


def _config():
    hosts = [line.split() for line in open(os.path.join(EXAMPLE, "deploy-hosts"))
             if line.strip() and not line.startswith("#")]
    assert len(hosts) == 1 and len(hosts[0]) == 2
    path = os.path.join(EXAMPLE, hosts[0][1])
    config = configparser.ConfigParser(interpolation=None)
    assert config.read(path) == [path]
    return config


def test_its_host_line_names_a_config_that_asks_for_no_key():
    config = _config()
    assert config["dashboard"]["name"] == "example"
    assert config["location"]["sources"] == "manual"
    assert config["weather"]["sources"] == "open-meteo"
    assert config["layout"]["sources"] == "static"
    assert not config.has_section("llm")


@pytest.mark.parametrize("form", ["landscape", "portrait"])
def test_its_layouts_pass_the_servers_check(form):
    config = _config()
    assert form in config["layout"]["form_factors"]
    with open(os.path.join(EXAMPLE, "layouts", f"{config['dashboard']['name']}.{form}.json")) as f:
        doc = json.load(f)
    assert doc["dashboard"] == config["dashboard"]["name"] and doc["formFactor"] == form
    panes, refusals = catalog_mod.load_repo()
    assert refusals == []
    assert validate_layout(doc, catalog=panes, feed_names=["weather", "config"]) == (True, [])
    # every pane it shows is plain code: the example needs no model
    level = {p["name"]: p["inference"]["level"] for p in panes}
    shown = [s["pane"] for slot in doc["states"]["home"]["slots"]
             for s in (slot.get("group") or [slot])]
    assert shown and all(level[name] == "procedural" for name in shown)


def test_its_nginx_site_serves_the_page_and_passes_the_api_on():
    with open(os.path.join(EXAMPLE, "config", "nginx", "dashboards")) as f:
        site = f.read()
    assert "root /var/www/dashboards/app;" in site
    assert "proxy_pass http://127.0.0.1:5000/api/;" in site

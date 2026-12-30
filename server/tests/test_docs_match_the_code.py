"""The guides name settings, keys, addresses and files. These tests notice when
the code has moved on without them, or they without the code."""

import json
import re
import sys
import types
from pathlib import Path

import dashboard_server as ds
from providers import load_config
from providers.config import DEFAULTS
from providers.registry import ProviderRegistry
from providers.secrets import ConfFileSecretsProvider

COMPOSER = Path(__file__).resolve().parents[2]
SERVER = COMPOSER / "server"
GUIDES = sorted([COMPOSER / "README.md", *(COMPOSER / "docs").rglob("*.md"), *(COMPOSER / "examples").rglob("*.md")])


def _code():
    return "\n".join(path.read_text() for path in SERVER.rglob("*.py")
                     if not {"tests", "inactive", ".venv"} & set(path.relative_to(SERVER).parts))


def test_every_setting_with_a_default_is_read_by_something():
    code = _code().replace((SERVER / "providers/config.py").read_text(), "")
    assert [key for key in DEFAULTS if key not in code] == []


def test_the_example_secrets_are_the_ones_the_code_reads():
    registry = ProviderRegistry()
    registry.load_defaults()
    handed_out = {key for kind in registry._secrets.values() for keys in kind.values() for key in keys.values()}
    in_the_config = {key for kind in registry._config.values() for keys in kind.values() for key in keys.values()}
    asked_for = set(re.findall(r"""secrets\.get\(\s*["']([\w-]+\.[\w-]+)["']""", _code()))
    example = (COMPOSER / "docs/secrets.conf.example").read_text()
    listed = set(re.findall(r"^#? ?([a-z][\w-]*\.[\w-]+) = ", example, re.M))
    # What the config has too (a router's address) is written there
    assert listed == (handed_out | asked_for) - in_the_config


def test_every_address_is_in_the_reference_and_every_one_there_is_answered():
    source = Path(ds.__file__).read_text()
    posts = set(re.findall(r'path == "(/api/[\w/-]+)"', source))
    reference = (COMPOSER / "docs/API_REFERENCE.md").read_text()
    named = {address.rstrip("/") for address in re.findall(r"/api/[a-z/-]+", reference)}
    # /api/ itself, and what goes on with a name: /api/feed/<name>
    assert named - {"/api", "/api/feed"} == set(ds._ROUTES) | posts | set(ds.ASKED_SCREEN_PATHS)


def test_the_guide_for_a_provider_of_your_own_works_as_it_is_written(tmp_path, monkeypatch):
    guide = (COMPOSER / "docs/REGISTRY_AND_EXTENSIONS.md").read_text().split("## End-to-end example")[1].split("\n## ")[0]
    (written,), settings = re.findall(r"```python\n(.*?)```", guide, re.S), re.findall(r"```ini\n(.*?)```", guide, re.S)
    module = types.ModuleType("providers.weather.my_weather")
    exec(written, module.__dict__)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    (tmp_path / "dashboard.conf").write_text("\n".join(settings[:2]))
    (tmp_path / "secrets.conf").write_text(settings[2])
    registry = ProviderRegistry()
    registry.load_from_file(str(tmp_path / "dashboard.conf"))
    provider = registry.instantiate("weather", "my-weather", ConfFileSecretsProvider(str(tmp_path / "secrets.conf")),
                                    load_config(str(tmp_path / "dashboard.conf")))
    assert (provider.name, provider.api_key, provider.endpoint, str(provider.timeout), provider.units) == (
        "my-weather", "YOUR_KEY", "https://api.example.com", "20", "imperial")


def test_the_files_the_guides_name_are_there():
    missing = []
    for guide in GUIDES:
        for name in re.findall(r"`((?:server|frontend|docs|examples|scripts)/[\w./-]*\w)/?`", guide.read_text()):
            if "/my_" not in name and not (COMPOSER / name).exists():
                missing.append(f"{guide.relative_to(COMPOSER)}: {name}")
    assert missing == []


def test_the_links_in_the_guides_lead_somewhere():
    dead = []
    for guide in GUIDES:
        for target in re.findall(r"\]\((?!https?:|mailto:)([^)\s]+)\)", guide.read_text()):
            path, _, heading = target.partition("#")
            linked = (guide.parent / path) if path else guide
            if not linked.exists():
                dead.append(f"{guide.relative_to(COMPOSER)}: {target}")
            elif heading:
                headings = re.findall(r"^#+ (.+)$", linked.read_text(), re.M)
                if heading not in {re.sub(r"[^\w\- ]", "", h.lower()).replace(" ", "-") for h in headings}:
                    dead.append(f"{guide.relative_to(COMPOSER)}: {target} (no such heading)")
    assert dead == []


def test_the_licence_list_is_of_the_packages_the_page_is_built_with():
    """Out of date: run frontend/scripts/third-party-licences.mjs."""
    lock = json.loads((COMPOSER / "frontend/package-lock.json").read_text())["packages"]
    built_in = {f"{path.rpartition('node_modules/')[2]} {package['version']}" for path, package in lock.items()
                if path and not {"dev", "optional", "peer"} & set(package)}
    listed = (COMPOSER / "frontend/public/third-party-licences.txt").read_text().partition("=" * 78)[0]
    assert set(re.findall(r"^(\S+ \S+): ", listed, re.M)) == built_in

"""deploy.sh from end to end, against a host that is a folder.

The script's own dry run gives what would run on the host. That is run here
with the host's paths moved into a temporary folder and with stand-ins for
systemctl, nginx and the journal, so the steps that matter when something is
wrong are tried: a refused site, a host with no unit, a server that dies."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

COMPOSER = Path(__file__).resolve().parents[2]
HOST_PATH = re.compile(r"(?<![\w.])/(?=(?:etc|var|usr/local)/)")

STAND_INS = {
    "systemctl": """
        echo "$@" >> "$HOST_ROOT/calls"
        unit="$HOST_ROOT/etc/systemd/system/dashboard-server.service"
        case "$1 $2" in
            "cat dashboard-server"|"start dashboard-server"|"stop dashboard-server") [ -f "$unit" ] || exit 5 ;;
            "is-active --quiet") [ ! -f "$HOST_ROOT/server-dies" ] || exit 3 ;;
        esac""",
    "nginx": """
        if grep -q refuse-me "$HOST_ROOT/etc/nginx/sites-available/dashboards"; then
            echo "nginx: [emerg] unknown directive" >&2; exit 1
        fi""",
    "journalctl": "echo ModuleNotFoundError: No module named providers",
    "sleep": "",
    # The page is not what is tried here
    "npm": """
        echo "$1" >> "$HOST_ROOT/npm-calls"
        [[ "$1" != install || "$*" == *--no-save* ]] || touch package-lock.json
        mkdir -p dist node_modules; echo page > dist/index.html""",
}


@pytest.fixture(scope="module")
def stand_ins(tmp_path_factory):
    """One folder for all tests: macOS looks at every new script before its first run."""
    folder = tmp_path_factory.mktemp("bin")
    for name, body in STAND_INS.items():
        (folder / name).write_text(f"#!/bin/bash\n{body}\n")
        (folder / name).chmod(0o755)
    return folder


class Host:
    def __init__(self, folder: Path, stand_ins: Path):
        self.root = folder / "host"
        for part in ("etc/nginx/sites-available", "etc/nginx/sites-enabled", "etc/ssh",
                     "etc/systemd/system", "usr/local/bin", "var/cache/dashboard/spool"):
            (self.root / part).mkdir(parents=True)
        (self.root / "etc/ssh/sshd_config").write_text("Port 22\n")
        # The composer, with a page folder that may be written to
        self.composer = folder / "composer"
        (self.composer / "frontend").mkdir(parents=True)
        shutil.copy(COMPOSER / "deploy.sh", self.composer)
        for part in ("server", "config", "frontend/src"):
            (self.composer / part).symlink_to(COMPOSER / part)
        self.deployment = folder / "deployment"
        shutil.copytree(COMPOSER / "examples" / "deployment", self.deployment)
        self.env = {**os.environ, "PATH": f"{stand_ins}:{os.environ['PATH']}",
                    "HOST_ROOT": str(self.root), "DASHBOARD_DEPLOYMENT": str(self.deployment)}

    def path(self, name):
        return self.root / name

    def install_unit(self):
        self.path("etc/systemd/system/dashboard-server.service").write_text("the host's own\n")

    def calls(self):
        log = self.path("calls")
        return log.read_text().splitlines() if log.exists() else []

    def deploy(self, host="example-dashboard"):
        dry = subprocess.run(["bash", str(self.composer / "deploy.sh"), host], capture_output=True,
                             text=True, env={**self.env, "DEPLOY_DRY_RUN": "1"})
        if dry.returncode:
            return dry
        script = dry.stdout[dry.stdout.index("\nset -e\n"):dry.stdout.rindex("[deploy] Done.")]
        # The archives are one very long line each, or many of the same length
        lines = [line if re.fullmatch(r"[A-Za-z0-9+/=]{60,}", line)
                 else HOST_PATH.sub(f"{self.root}/", line) for line in script.splitlines()]
        moved = "\n".join(lines) + "\n"
        assert not [line for line in lines if HOST_PATH.search(line.replace(str(self.root), ""))
                    and not re.fullmatch(r"[A-Za-z0-9+/=]{60,}", line)
                    and str(self.root) not in line], "a path of this machine would be written"
        return subprocess.run(["bash", "-s"], input=moved, capture_output=True, text=True, env=self.env)


@pytest.fixture
def host(tmp_path, stand_ins):
    return Host(tmp_path, stand_ins)


def test_a_fresh_host_gets_the_unit_the_site_and_a_running_server(host):
    done = host.deploy()
    assert done.returncode == 0, done.stderr
    unit = host.path("etc/systemd/system/dashboard-server.service").read_text().replace(f"{host.root}/", "/")
    assert unit.strip() == (COMPOSER / "config/common/systemd/dashboard-server.service").read_text().strip()
    # Without this line the server cannot find its own modules
    assert "Environment=PYTHONPATH=/usr/local/lib/python3" in unit
    calls = host.calls()
    assert calls.index("daemon-reload") < calls.index("enable dashboard-server") < calls.index("start dashboard-server")
    assert host.path("etc/nginx/sites-enabled/dashboards").resolve() == \
        host.path("etc/nginx/sites-available/dashboards").resolve()
    for shipped in ("usr/local/bin/dashboard_server.py", "usr/local/lib/python3/providers/__init__.py",
                    "usr/local/lib/python3/spool/feeds.py", "etc/dashboard/dashboard.conf",
                    "etc/dashboard/panes.json", "etc/dashboard/layouts/example.landscape.json",
                    "var/www/dashboards/app/index.html"):
        assert host.path(shipped).stat().st_size > 0, shipped


def test_the_page_is_built_with_the_packages_the_lock_file_names(host):
    """Once node_modules was there, it was what every later page was built with."""
    lock = host.composer / "frontend/package-lock.json"
    lock.write_text("{}")
    os.utime(lock, (0, 1_000_000_000))

    def npm_was_asked_to():
        host.path("npm-calls").unlink(missing_ok=True)
        assert host.deploy().returncode == 0
        return host.path("npm-calls").read_text().split()

    assert npm_was_asked_to() == ["install", "run"]
    assert npm_was_asked_to() == ["run"]
    os.utime(lock)   # a newer one, from a pull
    assert npm_was_asked_to() == ["install", "run"]


@pytest.mark.skipif(not shutil.which("rsync"), reason="stage-frontend.sh copies with rsync")
def test_a_deployments_page_files_are_laid_over_these_in_a_folder_of_their_own(host):
    shutil.copy(COMPOSER / "stage-frontend.sh", host.composer)
    lock = host.composer / "frontend/package-lock.json"
    lock.write_text("the composer's")
    os.utime(lock, (0, 1_000_000_000))
    (host.composer / "frontend/index.html").write_text("the composer's")
    own = host.deployment / "own-pages"
    own.mkdir()
    (own / "index.html").write_text("the deployment's")
    stage = host.root / "stage"

    def lay():
        subprocess.run(["bash", str(host.composer / "stage-frontend.sh"), str(own), str(stage)],
                       check=True, env=host.env)
        return host.path("npm-calls").read_text().split()

    assert lay() == ["install"]
    assert (stage / "index.html").read_text() == "the deployment's"
    assert (stage / "package-lock.json").read_text() == "the composer's"
    assert (stage / "node_modules").resolve() == (host.composer / "frontend/node_modules").resolve()
    assert (host.composer / "frontend/index.html").read_text() == "the composer's"
    assert lay() == ["install"]
    # Home screens kept beside the layouts come where the page looks for them, and go again
    homes, laid = host.deployment / "layouts/home", stage / "src/deployment/home"
    homes.mkdir(parents=True)
    (homes / "workshop.1.json").write_text("{}")
    (homes / "notes.txt").write_text("not one")
    lay()
    assert [p.name for p in laid.iterdir()] == ["workshop.1.json"]
    (homes / "workshop.1.json").unlink()
    (homes / "workshop.2.json").write_text("{}")
    lay()
    assert [p.name for p in laid.iterdir()] == ["workshop.2.json"]
    shutil.rmtree(homes)
    lay()
    assert not laid.exists()
    os.utime(lock)
    assert lay() == ["install", "install"]


def test_a_file_that_left_the_tree_leaves_the_host_and_the_folder_before_is_kept(host):
    host.install_unit()
    python = host.path("usr/local/lib/python3")
    (python / "providers").mkdir(parents=True)
    (python / "providers/gone.py").write_text("old\n")
    (python / "somebody_elses").mkdir()
    (host.deployment / "server/feeds_of_mine").mkdir(parents=True)
    (host.deployment / "server/feeds_of_mine/__init__.py").write_text("")
    done = host.deploy()
    assert done.returncode == 0, done.stderr
    assert (python / "providers/__init__.py").exists() and not (python / "providers/gone.py").exists()
    assert (python / "feeds_of_mine/__init__.py").exists()
    assert (python / ".before/providers/gone.py").read_text() == "old\n"
    assert (python / "somebody_elses").is_dir() and not (python / ".new").exists()
    assert host.deploy().returncode == 0
    assert (python / ".before/providers/__init__.py").exists() and not (python / ".before/providers/gone.py").exists()


def test_a_hosts_own_unit_is_left_alone(host):
    host.install_unit()
    assert host.deploy().returncode == 0
    assert host.path("etc/systemd/system/dashboard-server.service").read_text() == "the host's own\n"
    assert "enable dashboard-server" not in host.calls()


@pytest.mark.parametrize("before", ["server { listen 80; }\n", None])
def test_a_site_nginx_refuses_stops_the_deploy_with_the_host_as_it_was(host, before):
    host.install_unit()
    site = host.path("etc/nginx/sites-available/dashboards")
    if before:
        site.write_text(before)
    (host.deployment / "config/nginx/dashboards").write_text("refuse-me;\n")
    refused = host.deploy()
    assert refused.returncode != 0 and "nginx refuses this site" in refused.stderr
    assert (site.read_text() if site.exists() else None) == before
    assert not host.path("etc/nginx/sites-enabled/dashboards").is_symlink() or before
    assert not host.path("usr/local/bin/dashboard_server.py").exists()
    assert not {"stop dashboard-server", "restart nginx"} & set(host.calls())


def test_a_server_that_does_not_stay_up_fails_the_deploy_and_shows_its_log(host):
    host.path("server-dies").touch()
    failed = host.deploy()
    assert failed.returncode != 0
    assert "does not stay up" in failed.stderr and "ModuleNotFoundError" in failed.stderr
    assert "Service started" not in failed.stdout


def test_a_host_set_up_elsewhere_keeps_its_site_its_unit_and_its_sshd(host):
    host.install_unit()
    hosts = host.deployment / "deploy-hosts"
    hosts.write_text(re.sub(r"(?m)^(example-dashboard\s+\S+).*$", r"\1  host-setup-elsewhere", hosts.read_text()))
    assert "host-setup-elsewhere" in hosts.read_text()
    assert host.deploy().returncode == 0
    assert not host.path("etc/nginx/sites-available/dashboards").exists()
    assert host.path("etc/ssh/sshd_config").read_text() == "Port 22\n"
    assert "restart nginx" not in host.calls()


def test_a_layout_with_an_odd_name_is_a_file_and_nothing_else(host):
    host.install_unit()
    odd = "odd name; touch oops.json"
    shutil.copy(host.deployment / "layouts/example.landscape.json", host.deployment / "layouts" / odd)
    assert host.deploy().returncode == 0
    assert host.path(f"etc/dashboard/layouts/{odd}").exists()


def test_the_home_screens_descriptions_go_beside_the_layouts(host):
    host.install_unit()
    homes = host.deployment / "layouts/home"
    homes.mkdir(parents=True, exist_ok=True)
    (homes / "workshop.1.json").write_text('{"ask": "The kiln and the glazes"}')
    assert host.deploy().returncode == 0
    assert json.loads(host.path("etc/dashboard/layouts/home/workshop.1.json").read_text())["ask"]


def test_a_host_no_line_names_is_refused_before_anything_is_built(host):
    refused = host.deploy("somebody-elses-box")
    assert refused.returncode == 1 and "No config for host" in refused.stderr
    assert not host.calls()

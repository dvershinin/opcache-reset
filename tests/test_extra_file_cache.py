"""File caches that the calling process clears itself: its own opcache.file_cache, and those that
it cannot know about and GPS_OPCACHE_RESET_EXTRA_FILE_CACHE names."""

import uuid

import pytest
import requests

from common import (
    API_BASE,
    WP_BACKEND_URL,
    WP_NO_SHELL_URL,
    _host_headers,
    assert_only_scripts_are_gone,
    items_below,
)

# The value of the constant in docker-compose.yml, for the `wordpress` service only.
EXTRA_DIR = "/tmp/wp-cli-opcache"

# opcache.file_cache of the `wordpress` service, in Dockerfile.wordpress.
OWN_DIR = "/tmp/opcache"

# Laid out as PHP does it: <file_cache>/<32-hex system id>/<script path>.bin
ENTRY = "0123456789abcdef0123456789abcdef/var/www/html/old.php.bin"


def _cache(action, directory=EXTRA_DIR, api_base=API_BASE, **params):
    """Run an action in the WordPress container; return the state of `directory` after it."""
    r = requests.post(
        f"{api_base}/extra-file-cache",
        json={"action": action, "directory": directory, **params},
        headers=_host_headers(),
    )
    r.raise_for_status()
    return r.json()


def _simulate_update(api_base=API_BASE):
    """Fire upgrader_process_complete in the web server process."""
    r = requests.post(f"{api_base}/simulate-update", json={}, headers=_host_headers())
    r.raise_for_status()
    assert r.json()["success"] is True
    return r


def _directory(state):
    """What identifies the cache directory itself, which no reset may replace or change."""
    return {key: state[key] for key in ("exists", "inode", "uid", "gid", "mode")}


def _make_cli_stale(probe):
    """Leave V2 on disk while the CLI that caches in EXTRA_DIR still runs V1; return its state."""
    v1 = probe.deploy("V1")
    before = _cache("run_cli", script=str(probe.path))
    assert before["constant"] == EXTRA_DIR, before
    assert before["output"] == v1, before
    for script in probe.cached_as:
        assert any(file.endswith(script) for file in before["files"]), (script, before)

    probe.deploy("V2")
    stale = _cache("run_cli", script=str(probe.path))
    assert stale["output"] == v1, f"The CLI must run stale code before the reset: {stale}"
    return stale


@pytest.fixture(autouse=True)
def emptied_extra_dir():
    """Leave nothing behind for other tests or for the next run on a reused stack."""
    yield
    for name in {item.split("/")[0] for item in _cache("status")["tree"]}:
        _cache("remove", file=name)


def test_update_in_web_server_clears_wp_cli_cache(probe):
    """An update in wp-admin must not leave WP-CLI and cron running the old bytecode."""
    before = _make_cli_stale(probe)

    _simulate_update()

    # Neither the entry of plain scripts nor that of scripts in a phar, which WP-CLI itself is.
    cleared = _cache("status")
    assert cleared["tree"] == {}, cleared
    assert _directory(cleared) == _directory(before), (before, cleared)
    assert cleared["mode"] == "0700", cleared

    after = _cache("run_cli", script=str(probe.path))
    assert after["output"] == "V2 V2", after
    for script in probe.cached_as:
        assert any(file.endswith(script) for file in after["files"]), \
            f"The CLI must be able to cache again: {after}"


def test_update_in_web_server_spares_what_opcache_did_not_create(probe):
    """A shared cache directory, such as /tmp, loses OPcache's entries and nothing else."""
    planted = {directory: _cache("plant", directory=directory)["planted"] for directory in (OWN_DIR, EXTRA_DIR)}
    try:
        _make_cli_stale(probe)
        # The web server itself, with shared memory in front of its file cache.
        url = f"{WP_BACKEND_URL}/{probe.path.name}"
        v1 = probe.deploy("V1")
        assert [requests.get(url).text for _ in range(2)] == [v1, v1]
        probe.deploy("V2")
        assert requests.get(url).text == v1, "The web server must serve stale code before the reset"

        before = {directory: _cache("status", directory=directory) for directory in planted}
        for script in probe.cached_as:
            assert any(file.endswith(script) for file in before[OWN_DIR]["files"]), script

        update = _simulate_update()

        for directory, names in planted.items():
            after = _cache("status", directory=directory)
            assert_only_scripts_are_gone(names, before[directory]["tree"], after["tree"])
            assert _directory(after) == _directory(before[directory])
        names = planted[EXTRA_DIR]["untouched"] + planted[EXTRA_DIR]["mixed"]
        assert after["tree"] == items_below(after["tree"], names), "An entry of OPcache is left"
        assert [requests.get(url).text for _ in range(3)] == ["V2 V2"] * 3
        assert _cache("run_cli", script=str(probe.path))["output"] == "V2 V2"

        # Under WP_DEBUG the REST API turns _doing_it_wrong() into this header.
        assert "X-WP-DoingItWrong" not in update.headers, update.headers
    finally:
        for directory, names in planted.items():
            for name in names["untouched"] + names["mixed"]:
                _cache("remove", directory=directory, file=name)


def test_foreign_file_next_to_the_cache_survives():
    """The stray file stays, and it does not keep the real entry from being cleared."""
    _cache("write", file=ENTRY)
    before = _cache("write", file="notes.txt")
    assert before["files"] == [ENTRY, "notes.txt"], before

    _simulate_update()

    after = _cache("status")
    assert after["tree"] == {"notes.txt": before["tree"]["notes.txt"]}, (before, after)
    assert _directory(after) == _directory(before), (before, after)


def test_every_directory_of_an_array_is_cleared():
    """A wrong or missing directory neither suffers nor keeps the others from being cleared."""
    base = f"/tmp/gps-extra-{uuid.uuid4().hex}"
    home, relative, missing, sibling, read_only, cache = (
        f"{base}/{name}" for name in ("home", "relative", "missing", "sibling", "read-only", "cache")
    )
    try:
        untouched = {
            home: _cache("write", directory=home, file="public_html/index.php"),
            relative: _cache("write", directory=relative, file=ENTRY),
            f"{sibling}.rm": _cache("write", directory=f"{sibling}.rm", file=ENTRY),
        }
        _cache("write", directory=sibling, file=ENTRY)
        _cache("write", directory=cache, file=ENTRY)
        # Nothing can be renamed in this one, so its entry is deleted in place.
        _cache("write", directory=read_only, file=ENTRY, mode="0500")

        reset = _cache("wp_reset", constant=[home, relative.lstrip("/"), 42, missing, sibling, read_only, cache])
        assert "Success" in reset["output"], reset

        for directory, before in untouched.items():
            assert _cache("status", directory=directory)["tree"] == before["tree"], directory
        assert _cache("status", directory=missing)["exists"] is False
        for directory in (sibling, read_only, cache):
            state = _cache("status", directory=directory)
            assert state["exists"] is True and state["files"] == [], state

        # Only a value that cannot name a directory is a mistake worth reporting.
        reported = [line for line in reset["output"].splitlines() if "GPS_OPCACHE_RESET_EXTRA_FILE_CACHE" in line]
        for wrong in (relative.lstrip("/"), "integer"):
            assert any(f"names {wrong}," in line for line in reported), (wrong, reset)
        for fine in (home, missing, sibling, read_only, cache):
            assert not any(fine in line for line in reported), (fine, reset)
    finally:
        _cache("remove", directory=base, file="")


def test_missing_directory_of_the_own_process_is_created():
    """PHP does not create opcache.file_cache itself, and caches no files without it."""
    base = f"/tmp/gps-extra-{uuid.uuid4().hex}"
    try:
        reset = _cache(
            "wp_reset", directory=f"{base}/new/cache", ini={"opcache.file_cache": f"{base}/new/cache"}, constant=None
        )
        assert "Success" in reset["output"], reset
        assert reset["exists"] is True, reset
    finally:
        _cache("remove", directory=base, file="")


def test_reset_survives_disabled_filesystem_functions():
    """On PHP 8, calling one is a fatal error, which would also keep the pools from being reset."""
    before = _cache("write", file=ENTRY)

    reset = _cache("wp_reset", ini={"disable_functions": "rename,unlink"}, constant=EXTRA_DIR)

    assert "Success" in reset["output"], reset
    assert reset["tree"] == before["tree"], "Better not to start than to break off halfway"


def test_nothing_else_is_cleared_without_the_constant():
    """Opt-in: the same directory is not touched where wp-config.php does not name it."""
    if not WP_NO_SHELL_URL:
        pytest.skip("shell_exec-disabled WordPress service is not configured")

    api_base = f"{WP_NO_SHELL_URL}/wp-json/test/v1"

    def own_cache(action):
        r = requests.post(f"{api_base}/file-cache-fixture", json={"action": action}, headers=_host_headers())
        r.raise_for_status()
        return r.json()

    try:
        before = _cache("write", api_base=api_base, file=ENTRY)
        assert before["constant"] is None, before
        assert before["files"] == [ENTRY], before
        assert own_cache("setup")["marker_exists"] is True

        _simulate_update(api_base)

        assert own_cache("status")["marker_exists"] is False, "The reset did not run"
        assert _cache("status", api_base=api_base) == before
    finally:
        _cache("remove", api_base=api_base, file="")

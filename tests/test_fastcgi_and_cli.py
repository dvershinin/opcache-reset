"""Direct FastCGI reset client and WP-CLI command tests."""

import json
import shutil
from pathlib import Path
from urllib.parse import urlencode

import pytest
import requests

from common import (
    API_BASE,
    _host_headers,
    assert_only_scripts_are_gone,
)
from fastcgi_client import run_script

# =============================================================================
# FastCGI Direct Reset Tests
# These tests verify the direct FastCGI client for OPcache reset.
# =============================================================================

def test_begin_request_record_byte_layout():
    """BEGIN_REQUEST record is exactly 8-byte header + 8-byte body, warning-free.

    Regression for Sentry PHP-B2: pack() was handed one argument more than its
    format consumed, emitting "pack(): 1 arguments unused" on every reset.
    """
    r = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "test_begin_request_bytes"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    assert data["warnings"] == [], f"pack() emitted warnings: {data['warnings']}"
    record = bytes.fromhex(data["hex"])
    # Header: version=1, type=BEGIN_REQUEST(1), requestId=1, contentLength=8, padding=0, reserved.
    assert record[:8] == bytes([1, 1, 0, 1, 0, 8, 0, 0]), record[:8].hex()
    # Body: role=RESPONDER(1), flags=0 (no keep-alive), 5 reserved zero bytes.
    assert record[8:] == bytes([0, 1, 0, 0, 0, 0, 0, 0]), record[8:].hex()


def test_opcache_reset_function_works():
    """Test that opcache_reset() works in the PHP-FPM environment."""
    # Verify opcache_reset() can be called successfully
    r = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "test_opcache_reset_works"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    # opcache_reset() should succeed
    assert data["success"] is True, f"opcache_reset() failed: {data}"
    assert data["response"] == "OK", f"Expected 'OK' response, got: {data['response']}"


def test_cachetool_yml_setup_and_parsing():
    """Test that cachetool.yml can be created and parsed correctly."""
    # Cleanup first
    requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "cleanup_cachetool_yml"},
        headers=_host_headers()
    )

    # Create cachetool.yml with a test socket path
    setup = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "setup_cachetool_yml", "socket": "/run/php-fpm.sock"},
        headers=_host_headers()
    )
    setup.raise_for_status()
    setup_data = setup.json()

    assert setup_data["success"] is True, f"Failed to create cachetool.yml: {setup_data}"

    # Test that the YAML is parsed correctly
    parse = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "test_yml_parsing"},
        headers=_host_headers()
    )
    parse.raise_for_status()
    parse_data = parse.json()

    assert parse_data["success"] is True, f"YAML parsing failed: {parse_data}"
    assert parse_data["config_path"] is not None, "Config path should not be None"
    assert parse_data["socket"] == "/run/php-fpm.sock", \
        f"Expected socket '/run/php-fpm.sock', got: {parse_data['socket']}"

    # Cleanup
    requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "cleanup_cachetool_yml"},
        headers=_host_headers()
    )


def test_cachetool_yml_not_found_returns_null():
    """Test that missing cachetool.yml returns null socket."""
    # Cleanup to ensure no cachetool.yml exists
    requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "cleanup_cachetool_yml"},
        headers=_host_headers()
    )

    # Test parsing without a config file
    parse = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "test_yml_parsing"},
        headers=_host_headers()
    )
    parse.raise_for_status()
    parse_data = parse.json()

    assert parse_data["success"] is True
    assert parse_data["config_path"] is None, \
        f"Config path should be None when no cachetool.yml exists: {parse_data}"
    assert parse_data["socket"] is None, \
        f"Socket should be None when no cachetool.yml exists: {parse_data}"


def test_fastcgi_client_end_to_end():
    """End-to-end test: FastCGI client connects to PHP-FPM and resets OPcache.

    This test proves the complete FastCGI flow works:
    1. FastCGI client connects to PHP-FPM socket
    2. Sends request with GPS_OPCACHE_RESET_INTERNAL=1
    3. PHP-FPM executes opcache-file-cache.php
    4. Handler detects the param and calls opcache_reset()
    5. Returns success
    """
    r = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": "test_fastcgi_client_e2e", "socket": "/run/php/php-fpm.sock"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    # If socket doesn't exist, skip the test (PHP-FPM service not running)
    if not data["success"] and "Socket not found" in data.get("error", ""):
        import pytest
        pytest.skip("PHP-FPM socket not available - php-fpm service may not be running")

    assert data["success"] is True, f"FastCGI client E2E test failed: {data}"
    assert data["socket"] == "/run/php/php-fpm.sock", f"Wrong socket path: {data}"


# =============================================================================
# Pools With Their Own File Cache
# The CLI caller has no file cache, so only the handler running inside the pool
# can clear the pool's files. validate_timestamps=0: nothing else ever refreshes.
# =============================================================================

PLUGIN = "/var/www/html/wp-content/plugins/opcache-reset"
POOL_INFO = f"{PLUGIN}/tests/fixtures/pool-info.php"
CHECKOUT = Path(__file__).parent.parent


def _pool_info(pool, **query):
    """State of the pool, after the change that `action` asks for; see pool-info.php."""
    return json.loads(run_script(pool, POOL_INFO, query=urlencode(query, doseq=True)))


def _directory(info):
    """What identifies the cache directory itself, which no reset may replace or change."""
    return {key: info[key] for key in ("exists", "inode", "uid", "gid", "mode")}


def _fastcgi_test(action, pool):
    r = requests.post(
        f"{API_BASE}/fastcgi-test",
        json={"action": action, "socket": f"{pool}:9000"},
        headers=_host_headers()
    )
    r.raise_for_status()
    return r.json()


def _make_stale(pool, probe):
    """Leave V2 on disk while the pool still serves the V1 it cached; return its state."""
    v1 = probe.deploy("V1")
    assert [run_script(pool, probe.path) for _ in range(2)] == [v1, v1]
    probe.deploy("V2")
    assert run_script(pool, probe.path) == v1, "The pool must serve stale code before the reset"

    info = _pool_info(pool)
    assert info["bin_files"] > 0, f"The pool must have filled its file cache: {info}"
    for script in probe.cached_as:
        assert any(file.endswith(script) for file in info["tree"]), (script, info)
    assert info["mode"] == "0700", info
    return info


def _assert_fresh(pool, probe):
    """opcache_reset() only schedules a restart that a later request performs, so a
    single fresh answer would not prove that the old bytecode is gone for good."""
    assert [run_script(pool, probe.path) for _ in range(3)] == ["V2 V2"] * 3


def _reset_from_cli(pool):
    data = _fastcgi_test("cli_reset", pool)
    assert data["exit_code"] == 0, f"CLI reset failed: {data}"
    assert data["cli_file_cache"] == "", f"The CLI caller must have no file cache: {data}"


def _ask_as_2_4(pool):
    """Ask the pool for a reset the way the client of 2.4.x does; return the answer of the handler."""
    return run_script(pool, f"{PLUGIN}/opcache-reset.php", extra={"GPS_OPCACHE_RESET_INTERNAL": "1"})


def test_cli_reset_clears_file_cache_of_memory_pool(probe):
    """Memory + file cache: files go first, or memory refills with the old bytecode."""
    pool = "php-fpm-file-cache"
    before = _make_stale(pool, probe)
    assert before["file_cache_only"] is False, before

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    after = _pool_info(pool)
    assert _directory(after) == _directory(before), (before, after)
    assert after["manual_restarts"] > before["manual_restarts"], (before, after)


def test_cli_reset_clears_file_only_pool(probe):
    """file_cache_only=1: opcache_reset() cannot help, only deleting the files does.

    Nor may it take write access to the parent of the cache directory."""
    pool = "php-fpm-file-only"
    before = _make_stale(pool, probe)
    assert before["file_cache_only"] is True, before
    assert before["parent_writable"] is False, before

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    after = _pool_info(pool)
    assert _directory(after) == _directory(before), (before, after)
    assert after["bin_files"] > 0, f"The pool must be able to cache again: {after}"

    # The plugin's own client must be told OK, not RESET_FAILED.
    data = _fastcgi_test("test_fastcgi_client_e2e", pool)
    assert data["success"] is True, f"Direct reset of a file-only pool failed: {data}"


def test_reset_by_root_leaves_cache_directory_alone(probe):
    """The directory stays that of www-data. Replacing it would take a chown(), which
    whoever can write the parent directory can redirect with a symlink."""
    pool = "php-fpm-root"
    before = _make_stale(pool, probe)
    assert before["process_uid"] == 0, before
    assert (before["uid"], before["gid"]) == (33, 33), before

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    after = _pool_info(pool)
    assert _directory(after) == _directory(before), (before, after)


@pytest.mark.parametrize("pool", ["php-fpm-file-cache", "php-fpm-file-only", "php-fpm-root"])
def test_pool_reset_spares_what_opcache_did_not_create(pool, probe):
    """opcache.file_cache=/tmp is a setting that people use: only OPcache's entries may go."""
    planted = _pool_info(pool, action="plant")["planted"]
    try:
        before = _make_stale(pool, probe)

        _reset_from_cli(pool)

        after = _pool_info(pool)
        assert_only_scripts_are_gone(planted, before["tree"], after["tree"])
        assert _directory(after) == _directory(before), (before, after)
        _assert_fresh(pool, probe)
    finally:
        _pool_info(pool, **{"action": "remove", "names[]": planted["untouched"] + planted["mixed"]})


def test_unreadable_directory_does_not_keep_stale_scripts(probe):
    """A part of an entry that the pool may not read must not stop the rest from being cleared."""
    pool = "php-fpm-file-only"
    _make_stale(pool, probe)
    locked = _pool_info(pool, action="lock")
    assert len([name for name in locked["tree"] if name.endswith("/locked")]) >= 2, locked

    try:
        _reset_from_cli(pool)

        # What is left is out of the way, under a name that PHP never loads from.
        left = [name for name in _pool_info(pool)["tree"] if "/" not in name]
        assert left and all(".rm." in name for name in left), left
        _assert_fresh(pool, probe)
    finally:
        _pool_info(pool, action="unlock")

    # The next reset that can read the leftovers deletes them.
    _reset_from_cli(pool)
    assert not [name for name in _pool_info(pool)["tree"] if ".rm." in name]


@pytest.mark.parametrize("pool", ["php-fpm-file-cache", "php-fpm-file-only", "php-fpm-root"])
def test_files_that_others_leave_in_an_entry_do_not_keep_it_stale(pool, probe):
    """NFS, the Finder and an interrupted rsync all leave files behind. Those stay, the scripts go."""
    _make_stale(pool, probe)
    try:
        before = _pool_info(pool, action="pollute")["tree"]
        foreign = {name: item for name, item in before.items() if item.startswith("file ") and not name.endswith(".bin")}
        # In the entry of plain scripts and in that of scripts from a phar.
        assert len(foreign) == 6, before

        assert _ask_as_2_4(pool) == "OK"

        after = _pool_info(pool)["tree"]
        assert {name: item for name, item in after.items() if not item.startswith("dir ")} == foreign
        _assert_fresh(pool, probe)
    finally:
        _pool_info(pool, action="flush")


def test_symlink_in_an_entry_is_neither_followed_nor_ignored(probe):
    """PHP would load what it points at, so the reset cannot claim to have succeeded."""
    pool = "php-fpm-file-cache"
    _make_stale(pool, probe)
    try:
        before = _pool_info(pool, action="link")["tree"]
        kept = {name: item for name, item in before.items() if item.startswith("link ")}
        assert len(kept) == 2, before
        kept["elsewhere/old.php.bin"] = before["elsewhere/old.php.bin"]

        assert _ask_as_2_4(pool) == "RESET_FAILED"

        after = _pool_info(pool)["tree"]
        assert {name: item for name, item in after.items() if not item.startswith("dir ")} == kept
        # The entry itself is clean nevertheless.
        _assert_fresh(pool, probe)
    finally:
        _pool_info(pool, action="flush")


def test_entry_that_is_a_symlink_stays(probe):
    """It is not OPcache's, but PHP follows it: leave it alone and say that the reset failed."""
    pool = "php-fpm-file-cache"
    _make_stale(pool, probe)
    try:
        before = _pool_info(pool, action="detour")["tree"]
        assert [item.split()[0] for name, item in before.items() if "/" not in name] == ["link", "link", "dir"], before

        assert _ask_as_2_4(pool) == "RESET_FAILED"

        assert _pool_info(pool)["tree"] == before
    finally:
        _pool_info(pool, action="flush")


def test_root_clears_an_entry_with_the_privileges_of_its_owner(probe):
    """Or its owner could make root delete scripts elsewhere, by swapping a directory for a symlink."""
    pool = "php-fpm-root"
    _make_stale(pool, probe)
    try:
        # As if the pool of www-data had filled the cache. But a part of it belongs to root.
        _pool_info(pool, action="give")
        before = _pool_info(pool, action="lock")
        assert (before["process_uid"], before["process_gid"]) == (0, 0), before
        entries = {name: item.split()[2] for name, item in before["tree"].items() if "/" not in name}
        assert list(entries.values()) == ["33:33", "33:33"], before
        locked = [name for name in before["tree"] if name.endswith("/locked/old.php.bin")]
        assert len(locked) == 2, before

        _reset_from_cli(pool)

        # Root could have deleted that part. www-data cannot, it only moves its own entry away.
        after = _pool_info(pool)
        assert len([name for name in after["tree"] if ".rm." in name and name.endswith("/locked/old.php.bin")]) == 2, after
        # The pool has one worker, so this is the process that did it.
        assert (after["process_uid"], after["process_gid"]) == (0, 0), after
        _assert_fresh(pool, probe)
    finally:
        _pool_info(pool, action="flush")


def test_quoted_off_is_off(probe):
    """The memory reset must not be skipped because of how the pool's configuration spells `off`."""
    pool = "php-fpm-quoted-off"
    before = _make_stale(pool, probe)
    assert (before["file_cache_only"], before["only_setting"]) == (False, "off"), before

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    after = _pool_info(pool)
    assert after["manual_restarts"] > before["manual_restarts"], (before, after)


def test_disabled_functions_do_not_break_the_handler(probe):
    """On PHP 8 a call to one is a fatal error, which used to come before the memory reset."""
    pool = "php-fpm-no-rename"
    before = _make_stale(pool, probe)

    assert _ask_as_2_4(pool) == "RESET_FAILED"

    run_script(pool, probe.path)  # The restart happens on a later request.
    after = _pool_info(pool)
    assert after["manual_restarts"] > before["manual_restarts"], (before, after)
    assert after["tree"] == before["tree"], "Better not to start than to break off halfway"


# =============================================================================
# Updates of the Plugin Itself
# Unlike the other pools, php-fpm-upgrade caches the plugin, as a real one does.
# =============================================================================

def _install(source):
    """Replace the plugin that php-fpm-upgrade runs the way an update does: only files on disk change."""
    plugin = Path(PLUGIN)
    for item in plugin.iterdir():
        shutil.rmtree(item) if item.is_dir() else item.unlink()
    for file in source.glob("opcache-*.php"):
        shutil.copy(file, plugin)
    # Not a part of the plugin, and never cached.
    fixtures = plugin / "tests" / "fixtures"
    fixtures.mkdir(parents=True)
    for name in ("pool-info.php", "cache-directory.php"):
        shutil.copy(CHECKOUT / "tests" / "fixtures" / name, fixtures)


def _is_cached(info, file):
    return any(name.endswith(f"{PLUGIN}/{file}.bin") for name in info["tree"])


def test_update_from_2_4_3_takes_effect_in_the_pool(probe):
    """The pool never forgets the 2.4.3 handler that it has cached, so 2.5.0 must not ask for that file."""
    pool = "php-fpm-upgrade"
    _install(CHECKOUT / "tests" / "fixtures" / "opcache-reset-2.4.3")
    _pool_info(pool, action="flush")
    assert _ask_as_2_4(pool) == "OK"
    assert _is_cached(_pool_info(pool), "opcache-reset.php")

    _install(CHECKOUT)
    before = _make_stale(pool, probe)
    assert _is_cached(before, "opcache-reset.php"), before
    # The old name still gets the old handler, which claims success and clears no files.
    assert _ask_as_2_4(pool) == "OK"
    assert run_script(pool, probe.path) == "V1 V1"

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    # From now on, the old name leads to the new handler as well.
    probe.deploy("V3")
    assert run_script(pool, probe.path) == "V2 V2"
    assert _ask_as_2_4(pool) == "OK"
    assert run_script(pool, probe.path) == "V3 V3"


def test_handler_compiled_by_wp_cli_obeys_the_settings_of_the_pool(probe):
    """OPcache evaluates ini_get( 'name' ) when it compiles a script. A WP-CLI that has a file-only
    cache in the same directory must not talk the pool out of resetting its memory."""
    pool = "php-fpm-upgrade"
    _install(CHECKOUT)
    _pool_info(pool, action="flush")
    before = _make_stale(pool, probe)
    assert before["file_cache_only"] is False, before
    assert not _is_cached(before, "opcache-reset.php"), before
    assert _is_cached(_pool_info(pool, action="compile"), "opcache-reset.php")

    _reset_from_cli(pool)

    _assert_fresh(pool, probe)
    after = _pool_info(pool)
    assert after["manual_restarts"] > before["manual_restarts"], (before, after)


# =============================================================================
# WP-CLI Command Tests
# =============================================================================

def test_wpcli_opcache_reset():
    """Test 'wp opcache reset' command."""
    r = requests.post(
        f"{API_BASE}/wpcli",
        json={"command": "opcache reset"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    assert data["success"] is True, f"WP-CLI opcache reset failed: {data}"
    assert "Success" in data["output"], f"Expected success message in output: {data['output']}"


def test_wpcli_opcache_status():
    """Test 'wp opcache status' command."""
    r = requests.post(
        f"{API_BASE}/wpcli",
        json={"command": "opcache status"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    assert data["success"] is True, f"WP-CLI opcache status failed: {data}"
    # Should contain status table with expected properties
    assert "Cached Scripts" in data["output"], f"Expected 'Cached Scripts' in output: {data['output']}"
    assert "Memory" in data["output"], f"Expected 'Memory' in output: {data['output']}"


def test_wpcli_opcache_status_json():
    """Test 'wp opcache status --format=json' command."""
    r = requests.post(
        f"{API_BASE}/wpcli",
        json={"command": "opcache status --format=json"},
        headers=_host_headers()
    )
    r.raise_for_status()
    data = r.json()

    assert data["success"] is True, f"WP-CLI opcache status --format=json failed: {data}"

    # Parse the JSON output
    import json
    try:
        status = json.loads(data["output"])
        assert "enabled" in status, f"Expected 'enabled' key in JSON output: {status}"
        assert "cached_scripts" in status, f"Expected 'cached_scripts' key in JSON output: {status}"
        assert "memory_used" in status, f"Expected 'memory_used' key in JSON output: {status}"
    except json.JSONDecodeError as e:
        assert False, f"Failed to parse JSON output: {data['output']}, error: {e}"

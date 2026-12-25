"""Shared constants and helpers for the OPcache Reset test suite."""

import os
import time
import requests
from urllib.parse import urlparse

WP_URL = os.environ.get("WP_URL", "http://localhost:8080")
WP_BACKEND_URL = os.environ.get("WP_BACKEND_URL", WP_URL)
WP_NO_SHELL_URL = os.environ.get("WP_NO_SHELL_URL")
API_BASE = f"{WP_BACKEND_URL}/wp-json/test/v1"
DUMMY_API = f"{WP_BACKEND_URL}/wp-json/dummy/v1"  # Dummy plugin's REST API
_parsed = urlparse(WP_URL)
# When running in Docker, use localhost:8080 as Host header for WordPress
HOST_HEADER_VALUE = "localhost:8080" if _parsed.hostname == "wordpress" else _parsed.netloc


def _host_headers():
    return {"Host": HOST_HEADER_VALUE}


def items_below(tree, top_level):
    """The items of a cache directory that are, or are below, one of these top-level names."""
    return {name: item for name, item in tree.items() if name.split("/")[0] in top_level}


def assert_only_scripts_are_gone(planted, before, after):
    """Nothing of what gps_test_plant() put into a cache directory may change but its scripts in `mixed`."""
    untouched = items_below(before, planted["untouched"])
    assert len(untouched) > len(planted["untouched"]), before
    assert items_below(after, planted["untouched"]) == untouched

    # Deleting a script changes the time of its directory, so compare those by name.
    def mixed(tree):
        items = items_below(tree, planted["mixed"])
        return {name: "dir" if item.startswith("dir ") else item for name, item in items.items()}

    scripts = {name for name in mixed(before) if name.endswith("/old.php.bin")}
    assert len(scripts) == len(planted["mixed"]), before
    assert mixed(after) == {name: item for name, item in mixed(before).items() if name not in scripts}

"""Rules for opcache-file-cache.php that no pool in this stack can put to the test by itself."""

import re
from pathlib import Path


def _code():
    """The file without its comments."""
    source = (Path(__file__).parent.parent / "opcache-file-cache.php").read_text()
    return re.sub(r"(?m)^\s*//.*$|(?s:/\*.*?\*/)", "", source)


def test_the_clearing_checks_every_function_that_it_calls():
    """One that is missing from the list is a fatal error on hosts that disable it, before the memory reset."""
    code = _code()
    clearing = code[code.index("function gps_opcache_list_directory("):]
    called = set(re.findall(r"(?<![\w$>:])([a-z]\w*)\(", clearing))
    called = {name for name in called if not name.startswith(("gps_", "posix_"))} - {"array", "isset"}
    checked = re.search(r"\$functions = array\((.*?)\);", clearing, re.DOTALL).group(1)
    assert "rename" in called and "scandir" in called, called
    assert set(re.findall(r"'(\w+)'", checked)) == called


def test_no_static_variables():
    """PHP 7.4 corrupts them when OPcache restarts during a request; see gps_opcache_switch_back()."""
    assert not re.search(r"\bstatic\s+\$", _code())

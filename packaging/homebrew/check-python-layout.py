"""Verify the private interpreter's build metadata and installed module lookup."""

import _decimal
import hashlib
import importlib
import json
import sys
import sysconfig
import zlib
from pathlib import Path

import yaml


keg = Path(sys.argv[1]).resolve(strict=True)
runtime = keg / "libexec/cpython"
venv = keg / "libexec/venv"
stdlib = runtime / "lib/python3.13"
site = venv / "lib/python3.13/site-packages"
source = keg / ".cpython-build"
assert not source.exists(), source

# CPython's Makefile records the actual in-tree configure directory. These
# historical paths do not need to exist in the installed runtime.
data = importlib.import_module(sysconfig._get_sysconfigdata_name()).build_time_vars
for key, expected in {
    "abs_builddir": source,
    "abs_srcdir": source,
    "COVERAGE_INFO": source / "coverage.info",
    "COVERAGE_REPORT": source / "lcov-report",
}.items():
    assert data[key] == str(expected), (key, data[key], str(expected))

assert Path(sys.base_prefix).resolve() == runtime
assert Path(sys.prefix).resolve() == venv
paths = sysconfig.get_paths()
for key, expected in {
    "stdlib": stdlib,
    "purelib": site,
    "platlib": site,
    "scripts": venv / "bin",
}.items():
    assert Path(paths[key]).resolve(strict=True) == expected, (key, paths[key], str(expected))
for module, root in ((_decimal, stdlib), (zlib, stdlib), (sysconfig, stdlib), (yaml, site)):
    assert Path(module.__file__).resolve(strict=True).is_relative_to(root), module.__file__
assert _decimal.Decimal("1.25") * 4 == 5
assert zlib.decompress(zlib.compress(b"SPE")) == b"SPE"
assert yaml.safe_load("answer: 42") == {"answer": 42}

# Compare these hashes between builds to pinpoint any additional variation
# without publishing arbitrary toolchain or configuration strings.
print(json.dumps({
    key: hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    for key, value in data.items()
}, sort_keys=True, indent=2))

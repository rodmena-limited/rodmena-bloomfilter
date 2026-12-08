#!/usr/bin/env python3
"""Write tests/fixtures/compat_1_0_0/: what release 1.0.0 wrote, for later releases to read (SPEC 17 L19).

Run it with an interpreter that has rodmena-bloomfilter 1.0.0 installed from PyPI and nothing of
this checkout on its path:

    uv venv --python 3.13 out/compat/venv
    uv pip install --python out/compat/venv/bin/python --only-binary :all: \\
        --index-url https://pypi.org/simple rodmena-bloomfilter==1.0.0
    out/compat/venv/bin/python tools/gen_compat.py

It refuses any other version. For each filter of SHAPES it writes the snapshot of to_bytes(), the
file of save(), two pickles (the default protocol and protocol 2) and, where the class has
create(), the live file. manifest.json records the version, the interpreter, the installed
wheel's RECORD hash of the extension and the SHA-256 of every file written.

tests/test_compat_1_0.py reads these with the build under test. The files are committed: this
tool is run once per release that is added, never by the suite.
"""
import hashlib
import json
import pathlib
import pickle
import platform
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "compat_1_0_0"
VERSION = "1.0.0"
# name: (class, positional arguments, keyword arguments)
SHAPES = {
    "classic": ("BloomFilter", (500, 0.01), {"seed": 7}),
    "classic-concurrent": ("BloomFilter", (500, 0.01), {"seed": 7, "concurrent": True}),
    "blocked": ("BlockedBloomFilter", (500, 0.001), {"seed": 7}),
    "counting": ("CountingBloomFilter", (500, 0.01), {"seed": 7}),
    "scalable-classic": ("ScalableBloomFilter", (20, 0.01), {"seed": 7}),
    "scalable-blocked": ("ScalableBloomFilter", (20, 0.01), {"seed": 7, "kind": "blocked"}),
}
REMOVED = slice(40, 60)          # the Counting filter has these keys taken out again


def keys():
    """200 keys of every supported kind."""
    out = [b"", "", 0, -1, 2**63 - 1, -2**63, 2**70, "é€\U0001f600", b"\x00" * 300]
    out += [(i * 7919, f"key-{i}", i.to_bytes(3, "little") * (i % 5 + 1))[i % 3] for i in range(1, 192)]
    return out


def keys_digest():
    return hashlib.sha256(repr(keys()).encode()).hexdigest()


def main():
    import importlib.metadata

    import rodmena_bloomfilter
    if rodmena_bloomfilter.__version__ != VERSION:
        raise SystemExit(f"this interpreter has rodmena-bloomfilter {rodmena_bloomfilter.__version__}, not {VERSION}")
    if ROOT / "src" in pathlib.Path(rodmena_bloomfilter.__file__).resolve().parents:
        raise SystemExit("rodmena_bloomfilter was imported from this checkout's src/, not from an installed release")
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.iterdir():
        old.unlink()
    for name, (cls_name, args, kwargs) in SHAPES.items():
        cls = getattr(rodmena_bloomfilter, cls_name)
        f = cls(*args, **kwargs)
        f.update(keys())
        if cls_name == "CountingBloomFilter":
            for key in keys()[REMOVED]:
                assert f.remove(key) is True
        (OUT / f"{name}.snapshot").write_bytes(f.to_bytes())
        f.save(str(OUT / f"{name}.saved"))
        (OUT / f"{name}.pickle").write_bytes(pickle.dumps(f))
        (OUT / f"{name}.pickle2").write_bytes(pickle.dumps(f, protocol=2))
        if hasattr(cls, "create"):
            live = cls.create(str(OUT / f"{name}.live"), *args, **kwargs)
            live.update(keys())
            if cls_name == "CountingBloomFilter":
                for key in keys()[REMOVED]:
                    assert live.remove(key) is True
            live.flush()
            live.close()
    distribution = importlib.metadata.distribution("rodmena-bloomfilter")
    extension = [f for f in distribution.files if f.name.startswith("_ext.") and f.name.endswith(".so")]
    manifest = {
        "written_by": f"rodmena-bloomfilter {VERSION} from PyPI",
        "extension": {"file": extension[0].name, "record_hash": f"{extension[0].hash.mode}={extension[0].hash.value}"},
        "python": platform.python_version(), "machine": platform.machine(), "pickle_default_protocol":
        pickle.DEFAULT_PROTOCOL, "keys": len(keys()), "keys_sha256": keys_digest(),
        "files": {path.name: {"bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                  for path in sorted(OUT.iterdir())},
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"wrote {len(manifest['files'])} files and manifest.json to {OUT.relative_to(ROOT)}: "
          f"{sum(entry['bytes'] for entry in manifest['files'].values())} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())

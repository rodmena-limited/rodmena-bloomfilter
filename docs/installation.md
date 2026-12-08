# Installation

## Requirements

| | Supported |
|---|---|
| Operating system | Linux |
| Processor | x86-64 (Intel or AMD, 64-bit) |
| C library | glibc 2.17 or later, or musl 1.2 or later (Alpine Linux) |
| Python | CPython 3.10, 3.11, 3.12, 3.13, 3.14, 3.15 |
| Free-threaded Python | CPython 3.14t and 3.15t |
| Other Python packages | none |

macOS, Windows, FreeBSD, ARM processors and PyPy are not supported in version 1.1.0.

## Install from PyPI

```sh
pip install rodmena-bloomfilter
```

`pip` picks the wheel that matches your Python version and C library. Nothing is compiled on your
machine and no other package is installed.

To pin the version, which is recommended for anything you deploy:

```sh
pip install rodmena-bloomfilter==1.1.0
```

With `uv`, Poetry or a `requirements.txt` file the package name is the same, `rodmena-bloomfilter`.
The module you import is spelled with an underscore:

```python
import rodmena_bloomfilter

assert rodmena_bloomfilter.__version__ == "1.1.0"
```

## Check that it works

This program creates a filter, adds a key and reads it back. It prints nothing when all is well.

```python
from rodmena_bloomfilter import BloomFilter

f = BloomFilter(1000)
f.add("installed")
assert "installed" in f and "missing" not in f
```

## Which file you get

Version 1.1.0 consists of 17 files on PyPI: one source distribution and 16 wheels.

| Python | glibc Linux (`manylinux`) | Alpine Linux (`musllinux`) |
|---|---|---|
| 3.10 | yes | yes |
| 3.11 | yes | yes |
| 3.12 | yes | yes |
| 3.13 | yes | yes |
| 3.14 | yes | yes |
| 3.15 | yes | yes |
| 3.14 free-threaded | yes | yes |
| 3.15 free-threaded | yes | yes |

A wheel is uploaded only after the test suite has passed inside the container that built it. The
glibc wheels are run a second time outside the container, on CentOS Stream 9.

The wheels contain one compiled module, the Python package and its type stubs. The compiled module
links only against the C library of the system.

## Containers

The glibc wheels fit images based on Debian, Ubuntu and Red Hat, and the musl wheels fit images
based on Alpine. The same `pip install` line works in both, and no compiler or system package has
to be added to the image. The musl wheel was installed from PyPI and exercised in an Alpine-based
image after release.

## Verified installs

For environments that require it, `pip` can check each downloaded file against a known SHA-256
hash. The hashes of all 17 files are published on the package's page on PyPI and in `RELEASE.md`
in the source repository.

```sh
pip download rodmena-bloomfilter==1.1.0 --no-deps -d ./wheels
sha256sum ./wheels/*
```

To install on a machine without internet access, download the wheel on a connected machine with
the line above, copy the file across and install it by path:

```sh
pip install ./wheels/rodmena_bloomfilter-1.1.0-*.whl
```

## Building from source

On a supported platform you should not need to. If you want to, the source distribution builds
with a C compiler and the Python development headers and nothing else:

```sh
pip install --no-binary rodmena-bloomfilter rodmena-bloomfilter==1.1.0
```

The build refuses 32-bit and big-endian targets. It has been built and tested on Linux x86-64
only.

## Upgrading

Later 1.x releases read the snapshots and filter files written by 1.0.0, and the interface
documented here stays ([Versioning, support and licence](versioning-and-support.md)). An upgrade
within 1.x needs no change to your code or your files.

## Removing

```sh
pip uninstall rodmena-bloomfilter
```

Snapshots and filter files you created are ordinary files and stay where you put them.

## If the installation fails

| What you see | Why | What to do |
|---|---|---|
| `No matching distribution found` | the platform or Python version is not supported, and `pip` found no wheel | use Linux x86-64 with CPython 3.10 or later |
| `pip` starts compiling C code and fails | no wheel matched and `pip` fell back to the source distribution | as above; on a supported platform, upgrade `pip` |
| `ModuleNotFoundError: No module named 'rodmena_bloomfilter'` | the package went into a different Python environment than the one running your program | install with the same interpreter: `python -m pip install rodmena-bloomfilter` |

More problems and their answers are on the
[Troubleshooting and FAQ](troubleshooting-and-faq.md) page.

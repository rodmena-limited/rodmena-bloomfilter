# Versioning, support and licence

## Version numbers

Releases are numbered `major.minor.patch`.

| Part | Changes when | Your code and files |
|---|---|---|
| patch (1.0.**1**) | a defect is fixed | no change needed |
| minor (1.**1**.0) | something is added | no change needed; existing calls behave as before |
| major (**2**.0.0) | a documented behaviour or a file format changes incompatibly | read the release notes before upgrading |

## What is stable within 1.x

- **The interface.** Every class, method, argument, property and exception in the
  [API reference](api-reference.md) keeps its name and its meaning. A release may add new ones.
- **The files.** Every 1.x release reads the snapshots and filter files written by every other
  1.x release.
- **The bits.** The same class, capacity, rate, seed and keys give the same bits in every 1.x
  release and on every supported system. Filters built by different releases can be compared and
  combined.

Names that begin with an underscore and the exact wording of error messages are not part of the
stable interface. The `status` attribute of an exception, which release 1.1.0 added, is part of
it, and so is the status name at the start of a message.

## Supported environments

| | Version 1.1.0 |
|---|---|
| Operating system | Linux |
| Processor | x86-64 |
| C library | glibc 2.17 or later, musl 1.2 or later |
| Python | CPython 3.10 to 3.15, and the free-threaded builds of 3.14 and 3.15 |

Python 3.9 is not supported, because it had reached its end of life before 1.0.0 was released.

## Maturity

Version 1.1.0 is classified as beta on PyPI. Its interface and formats are final for 1.x. The
classification is there because, at the time of release, the library had not yet been run in
production. The checks it passed before release are summarised in the
[Release notes](release-notes.md).

## Getting help and reporting problems

The library is developed and maintained by Rodmena Limited
([rodmena.com](https://rodmena.com)).

Before reporting, check the [Troubleshooting and FAQ](troubleshooting-and-faq.md) page. A report
that can be acted on quickly contains:

- the library version (`rodmena_bloomfilter.__version__`) and the Python version;
- the Linux distribution and whether it runs in a container;
- the shortest program that shows the problem;
- for a wrong answer, a snapshot of the filter (`to_bytes()`) and the key concerned.

```python
import platform, sys
import rodmena_bloomfilter

details = {
    "rodmena-bloomfilter": rodmena_bloomfilter.__version__,
    "python": sys.version.split()[0],
    "machine": platform.machine(),
    "system": platform.system(),
}
assert details["rodmena-bloomfilter"] == "1.1.0" and details["system"] == "Linux"
```

Report a suspected security problem privately to Rodmena, and do not include it in a public issue.

## Licence

`rodmena-bloomfilter` is released under the **Apache License, Version 2.0**. You may use it in
commercial and closed-source products, modify it and redistribute it, under the terms of that
licence. The licence text is in the `LICENSE` file of the package.

The package includes the XXH3 hash function from the xxHash project by Yann Collet, under the
**BSD 2-Clause** licence. The required notice is in the `NOTICE` file of the package.

The library has no other third-party components and no runtime dependencies.

## Source and package

- Package: [pypi.org/project/rodmena-bloomfilter](https://pypi.org/project/rodmena-bloomfilter/)
- Source: [github.com/rodmena-limited/rodmena-bloomfilter](https://github.com/rodmena-limited/rodmena-bloomfilter)
- Release record with file hashes: `RELEASE.md` in the source repository.

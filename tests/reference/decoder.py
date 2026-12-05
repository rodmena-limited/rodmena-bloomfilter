"""Independent reader and writer for the snapshot format, written from the table in SPEC 4.

It shares no code with the library: `struct` for the layout, and the PyPI
`xxhash` package for the two checksums (imported only by the functions that
need it, so plain decoding works where that package is not installed).

  offset  size  field
       0     8  magic  b"RDMNBLM\\0"
       8     2  format version (1)
      10     1  kind (1 Classic)
      11     1  scheme (1)
      12     1  file type (1 snapshot, 2 live)
      13     1  k (probes per key)
      14     2  fpr grid index j: fpr = 2^(-j/32)
      16     8  seed
      24     8  capacity
      32     8  units (bits)
      40     8  payload bytes
      48    72  reserved, zero
     120     8  XXH3-64 of bytes 0..119
     128     n  payload
   128+n     8  XXH3-64 of the payload
"""
import struct

HEADER = struct.Struct("<8sHBBBBHQQQQ72sQ")
FIELDS = ("magic", "version", "kind", "scheme", "file_type", "k", "grid", "seed", "capacity", "units",
          "payload_bytes", "reserved", "header_sum")
MAGIC = b"RDMNBLM\0"


def decode(data):
    """Every field of a snapshot, without checking any of them."""
    data = bytes(data)
    out = dict(zip(FIELDS, HEADER.unpack_from(data, 0), strict=False))
    end = 128 + out["payload_bytes"]
    out["payload"] = data[128:end]
    out["payload_sum"] = struct.unpack_from("<Q", data, end)[0] if len(data) >= end + 8 else None
    out["trailing"] = data[end + 8:]
    return out


def popcount(data):
    return int.from_bytes(data, "little").bit_count()


def checksum(data):
    import xxhash
    return xxhash.xxh3_64_intdigest(bytes(data), seed=0)


def seal(snapshot):
    """Recompute both checksums of an edited snapshot, taking its fields at face value."""
    raw = bytearray(snapshot)
    struct.pack_into("<Q", raw, 120, checksum(raw[:120]))
    end = len(raw) - 8
    struct.pack_into("<Q", raw, end, checksum(raw[128:end]))
    return bytes(raw)


def build(*, k, grid, seed, capacity, payload, kind=1, file_type=1, units=None):
    """Assemble a snapshot from its parts. units: bits for Classic (the default), blocks for Blocked."""
    units = len(payload) * 8 if units is None else units
    head = HEADER.pack(MAGIC, 1, kind, 1, file_type, k, grid, seed, capacity, units, len(payload),
                       bytes(72), 0)
    return seal(head + bytes(payload) + bytes(8))


def decode_scalable(data):
    """A Scalable snapshot (kind 4): the outer header's fields, and under "stages" one decoded
    snapshot per stage with its "inserted" count. Nothing is checked.

        128 bytes  header: kind 4, k = kind of the stages, units = number of stages,
                   capacity = capacity of the first stage, grid = grid index of the requested rate
        per stage  inserted count (u64), then a complete snapshot of the stage
        8 bytes    XXH3-64 of everything after the header
    """
    data = bytes(data)
    out = dict(zip(FIELDS, HEADER.unpack_from(data, 0), strict=False))
    at, stages = 128, []
    for _ in range(out["units"]):
        inserted = struct.unpack_from("<Q", data, at)[0]
        size = 128 + HEADER.unpack_from(data, at + 8)[FIELDS.index("payload_bytes")] + 8
        stage = decode(data[at + 8:at + 8 + size])
        stage["inserted"] = inserted
        stages.append(stage)
        at += 8 + size
    out["stages"] = stages
    out["payload_sum"] = struct.unpack_from("<Q", data, at)[0] if len(data) >= at + 8 else None
    out["trailing"] = data[at + 8:]
    return out


def build_scalable(*, stage_kind, grid, seed, capacity, stages):
    """Assemble a Scalable snapshot. stages: (inserted count, the stage's own snapshot) for each."""
    body = b"".join(struct.pack("<Q", inserted) + bytes(snapshot) for inserted, snapshot in stages)
    head = HEADER.pack(MAGIC, 1, 4, 1, 1, stage_kind, grid, seed, capacity, len(stages), len(body), bytes(72), 0)
    return seal(head + body + bytes(8))

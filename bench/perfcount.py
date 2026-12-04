"""CPU cycle and instruction counters for one thread, via perf_event_open (Linux).

Wall-clock timing on the development laptop spreads 33-85 % run to run, so the
performance gate counts user-space cycles and instructions of the measuring
thread instead. A repetition is CONTAMINATED, and must be discarded, if the
thread was preempted during it or the counters were not running all the time.

Only user space is counted (kernel.perf_event_paranoid = 2 allows that without
privileges), so page faults and other kernel work are invisible here: scenarios
must pre-fault their memory.
"""
import ctypes
import fcntl
import math
import os
import resource
import struct
from collections import namedtuple

SYS_PERF_EVENT_OPEN = 298                      # x86_64
PERF_TYPE_HARDWARE = 0
HW_CPU_CYCLES, HW_INSTRUCTIONS = 0, 1
FORMAT_TIME_ENABLED, FORMAT_TIME_RUNNING = 1, 2
FLAG_DISABLED, FLAG_EXCLUDE_KERNEL, FLAG_EXCLUDE_HV = 1 << 0, 1 << 5, 1 << 6
IOC_ENABLE, IOC_DISABLE, IOC_RESET, IOC_FLAG_GROUP = 0x2400, 0x2401, 0x2403, 1
ATTR_SIZE = 64                                 # PERF_ATTR_SIZE_VER0

Sample = namedtuple("Sample", "cycles instructions preemptions clean")
# One pass over a key set, measured chunk by chunk: counts cover the clean chunks only.
Pass = namedtuple("Pass", "cycles instructions clean_keys total_keys results")


class Unavailable(RuntimeError):
    """perf_event_open is not permitted or not supported here."""


def _open(config, group_fd):
    flags = FLAG_EXCLUDE_KERNEL | FLAG_EXCLUDE_HV | (FLAG_DISABLED if group_fd == -1 else 0)
    # type u32, size u32, config u64, sample_period u64, sample_type u64, read_format u64, flags u64
    attr = struct.pack("IIQQQQQ", PERF_TYPE_HARDWARE, ATTR_SIZE, config, 0, 0,
                       FORMAT_TIME_ENABLED | FORMAT_TIME_RUNNING, flags).ljust(ATTR_SIZE, b"\0")
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    fd = libc.syscall(SYS_PERF_EVENT_OPEN, ctypes.c_char_p(attr), 0, -1, group_fd, 0)   # this thread, any CPU
    if fd < 0:
        err = ctypes.get_errno()
        raise Unavailable(f"perf_event_open failed: {os.strerror(err)} (errno {err})")
    return fd


class Counters:
    """Cycles and instructions of the calling thread, counted as one group."""

    def __init__(self):
        if os.uname().machine != "x86_64":
            raise Unavailable("only x86_64 is supported")
        self.cycles = _open(HW_CPU_CYCLES, -1)
        try:
            self.instructions = _open(HW_INSTRUCTIONS, self.cycles)
        except Unavailable:
            os.close(self.cycles)
            raise

    def close(self):
        os.close(self.instructions)
        os.close(self.cycles)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @staticmethod
    def _read(fd):
        return struct.unpack("QQQ", os.read(fd, 24))      # value, time enabled, time running

    def measure(self, fn):
        """Run fn() once and return a Sample for it."""
        fcntl.ioctl(self.cycles, IOC_RESET, IOC_FLAG_GROUP)
        before = resource.getrusage(resource.RUSAGE_THREAD).ru_nivcsw
        fcntl.ioctl(self.cycles, IOC_ENABLE, IOC_FLAG_GROUP)
        fn()
        fcntl.ioctl(self.cycles, IOC_DISABLE, IOC_FLAG_GROUP)
        preemptions = resource.getrusage(resource.RUSAGE_THREAD).ru_nivcsw - before
        cycles, enabled, running = self._read(self.cycles)
        instructions, _, _ = self._read(self.instructions)
        return Sample(cycles, instructions, preemptions, preemptions == 0 and enabled == running)


def measure_chunks(counters, fn, chunks):
    """Call fn(chunk) for every chunk, each one measured on its own.

    A whole pass is too long to stay un-preempted on a busy machine, so only
    the preempted chunks are dropped: cycles and instructions are summed over
    clean chunks, and `clean_keys` says how many keys those cover. Every
    chunk's return value is kept, clean or not.
    """
    cycles = instructions = clean_keys = total_keys = 0
    results = []
    for chunk in chunks:
        box = []
        sample = counters.measure(lambda chunk=chunk, box=box: box.append(fn(chunk)))
        results.append(box[0])
        total_keys += len(chunk)
        if sample.clean:
            cycles += sample.cycles
            instructions += sample.instructions
            clean_keys += len(chunk)
    return Pass(cycles, instructions, clean_keys, total_keys, results)


def pin_to_one_cpu(cpu=None):
    """Pin the process to one CPU (the last allowed one by default). Returns it."""
    cpu = max(os.sched_getaffinity(0)) if cpu is None else cpu
    os.sched_setaffinity(0, {cpu})
    return cpu


# Two-sided 97.5 % Student t quantiles; index = degrees of freedom.
_T975 = (None, 12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179,
         2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060,
         2.056, 2.052, 2.048, 2.045, 2.042)
MIN_PAIRS = 8


def ratio_interval(ratios):
    """(geometric mean, low, high): 95 % interval of the mean of paired ratios, on the log scale."""
    n = len(ratios)
    logs = [math.log(r) for r in ratios]
    mean = sum(logs) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in logs) / (n - 1))
    half = _T975[min(n - 1, 30)] * sd / math.sqrt(n)
    return math.exp(mean), math.exp(mean - half), math.exp(mean + half)


def verdict(ratios):
    """WIN / LOSS / INCONCLUSIVE for paired ratios rival / ours (above 1 = we are faster).

    WIN needs the whole 95 % interval above 1, LOSS the whole interval below 1.
    Fewer than MIN_PAIRS clean pairs is INCONCLUSIVE whatever the numbers say.
    """
    if len(ratios) < MIN_PAIRS:
        return "INCONCLUSIVE"
    _, low, high = ratio_interval(ratios)
    if low > 1.0:
        return "WIN"
    if high < 1.0:
        return "LOSS"
    return "INCONCLUSIVE"

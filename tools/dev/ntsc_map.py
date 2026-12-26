"""Resolve only explicitly evidenced code intervals when preparing a version-specific pack.

Input is a private analysis JSON: units [{unit, runs: [[source_start, source_end, delta], ...]}].
Intervals are half-open. This module never guesses a mapping across gaps or between overlays.
It does not establish the semantic correctness of the evidence supplied to it.
"""
import bisect
import json
from pathlib import Path


class MappingError(ValueError):
    pass


class AddressMap:
    def __init__(self, evidence):
        self.units = {}
        for unit in evidence["units"]:
            name = unit["unit"]
            if name in self.units:
                raise MappingError("duplicate unit: " + name)
            runs = []
            for lo, hi, delta in sorted(unit["runs"]):
                if not (0 <= lo < hi <= 0x100000000) or (lo | hi | delta) & 3:
                    raise MappingError("invalid code interval: %r" % ([lo, hi, delta],))
                if not (0 <= lo + delta < hi + delta <= 0x100000000):
                    raise MappingError("mapped interval outside guest address space")
                if runs and lo < runs[-1][1]:
                    if delta != runs[-1][2]:
                        raise MappingError("conflicting evidence in %s at %08x" % (name, lo))
                    runs[-1] = (runs[-1][0], max(hi, runs[-1][1]), delta)
                else:
                    runs.append((lo, hi, delta))
            self.units[name] = ([r[0] for r in runs], runs)

    @classmethod
    def load(cls, path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def code(self, addr, unit="main"):
        if not isinstance(addr, int) or addr & 3:
            raise MappingError("code address must be a word-aligned integer")
        if unit not in self.units:
            raise MappingError("unknown code unit: " + unit)
        starts, runs = self.units[unit]
        i = bisect.bisect_right(starts, addr) - 1
        if i < 0 or addr >= runs[i][1]:
            raise MappingError("no evidence for %s:%08x" % (unit, addr))
        return addr + runs[i][2]

"""Read/check/update adapters for immutable ISO artifacts.

Discovery reads only bounded embedded metadata. Verification reads the real ISO;
repair stages only checked user settings, then regenerates code/data from the disc.
The previous image remains untouched until the ISO writer publishes a valid image.
"""
import hashlib
import json
import os
from pathlib import Path

from . import psp_iso
from .iso9660 import IsoError


def is_iso(path):
    return bool(path and str(path).lower().endswith(".iso") and not os.path.isdir(path))


def load(path):
    try:
        raw = psp_iso.read_iso_file(path, psp_iso.MANIFEST_PATH)
        if len(raw) > 2 * 1024 * 1024:
            return None
        outer = json.loads(raw.decode("ascii"))
        m = outer.get("metadata", {}).get("conversion")
        if (outer.get("schema") != 1 or outer.get("profile") != "umdgen-xa-v1" or not isinstance(m, dict)
                or m.get("format") != 1 or not isinstance(m.get("files"), dict)
                or (m.get("options") or {}).get("output_format") != "iso"):
            return None
        return m
    except (OSError, ValueError, KeyError, TypeError, IsoError, RecursionError):
        return None


def verify(path, progress=None, quick=False):
    from .manifest import VerifyReport
    m = load(path)
    rep = VerifyReport(path, m)
    try:
        result = psp_iso.inspect_iso(path, verify_hashes=not quick)
        if m is None:
            return rep
        rep.files = len(result["entries"])
        rep.bytes = rep.checked = result["bytes"]
        if progress:
            progress.check_cancel()
            progress.pct("check", rep.bytes, rep.bytes, "bytes")
    except (OSError, ValueError) as e:
        rep.corrupt.append("ISO: " + str(e))
    return rep


def _checked_read(path, name, outer):
    data = psp_iso.read_iso_file(path, name)
    item = outer.get("files", {}).get(name)
    if not item or item.get("size") != len(data) or item.get("sha256") != hashlib.sha256(data).hexdigest():
        raise ValueError("previous ISO metadata/media differs: " + name)
    return data


def preserved_settings(path, destination):
    """Copy only hash-checked user settings to an owned stage; never touch the ISO.

    Source-backed repair may replace damaged game bytes, but must not silently
    replace damaged/unreadable user settings with a default.
    """
    from . import manifest as mf
    m = load(path)
    if m is None:
        raise ValueError("the ISO has no supported converter manifest")
    outer = json.loads(psp_iso.read_iso_file(path, psp_iso.MANIFEST_PATH).decode("ascii"))
    mapping = psp_iso.decode_pathmap(psp_iso.read_iso_file(path, psp_iso.MAP_PATH))
    base = Path(destination).resolve()
    base.mkdir(parents=True, exist_ok=True)
    for logical, item in m["files"].items():
        if item.get("kind") != "user":
            continue
        psp_iso._safe_path(logical)
        physical = mapping.get(logical)
        if physical is None:
            raise ValueError("previous ISO settings missing: " + logical)
        data = _checked_read(path, "PSP_GAME/USRDIR/" + physical, outer)
        if item.get("sha256") != hashlib.sha256(data).hexdigest():
            raise ValueError("previous ISO settings disagree with conversion manifest")
        target = (base / logical).resolve()
        if os.path.commonpath((str(base), str(target))) != str(base):
            raise ValueError("settings path escapes owned stage")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    mf.write(str(base), m)
    return m


def old_media(path, destination):
    """Return checked previous XMB assets/title without extracting game data."""
    from ps2rc.pbp import Sfo
    outer = json.loads(psp_iso.read_iso_file(path, psp_iso.MANIFEST_PATH).decode("ascii"))
    sfo = Sfo.parse(_checked_read(path, "PSP_GAME/PARAM.SFO", outer))
    result = {"title": sfo.get("TITLE"), "files": {}}
    Path(destination).mkdir(parents=True, exist_ok=True)
    for slot in ("ICON0.PNG", "ICON1.PMF", "PIC0.PNG", "PIC1.PNG", "SND0.AT3"):
        name = "PSP_GAME/" + slot
        if name in outer.get("files", {}):
            target = Path(destination, slot)
            target.write_bytes(_checked_read(path, name, outer))
            result["files"][slot] = str(target)
    return result


def plan_update(path, source=None, progress=None, repo=None, **opts):
    from . import VERSION, repo_root
    from .audience import resolve_audience
    from .identify import list_packs
    from .manifest import UpdatePlan
    from .pipeline import runtime_fingerprint
    rep = verify(path, progress)
    m = rep.manifest or {}
    current = None
    for name, pack in list_packs(repo or repo_root()):
        if name == (m.get("pack") or {}).get("name") and not isinstance(pack, Exception):
            current = runtime_fingerprint(repo or repo_root(), pack, (m.get("options") or {}).get("profile"),
                                          resolve_audience(opts.get("audience"), pack.get("build.release_policy")),
                                          opts.get("guard_assets"), output_format="iso")
            break
    plan = UpdatePlan()
    plan.report = rep
    changed = not rep.ok or m.get("runtime") != current or m.get("converter") != VERSION
    plan.add(os.path.basename(path), "rebuild" if changed else "keep",
             "the runtime or the game pack changed since it was made" if changed else "OK", changed)
    if changed:
        plan.notes.append("ISO updates rebuild atomically from your disc; checked settings and menu assets are kept.")
    return plan

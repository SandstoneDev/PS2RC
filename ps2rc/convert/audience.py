"""Per-project build audiences and accidental cache/packaging barriers.

A pack may opt into physical-psp ([build] release_policy): its program then refuses to start in an emulator. Our packs
do not. The checks below keep objects of one audience out of a build for another.
"""
import argparse
import hashlib
import shutil
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

AUDIENCES = ("general-psp", "physical-psp", "private-qa")


def resolve_audience(requested=None, release_policy=None):
    """Resolve after selecting a pack; PROFILE never changes release policy."""
    if release_policy not in (None, "general-psp", "physical-psp"):
        raise ValueError("unknown pack release policy: %r" % release_policy)
    if requested is not None and requested not in AUDIENCES:
        raise ValueError("unknown build audience: %r" % requested)
    if release_policy == "physical-psp" and requested == "general-psp":
        raise ValueError("this pack requires physical-psp; general-psp would bypass its official policy; "
                         "use private-qa for private tests or change release_policy in the pack")
    return requested or release_policy or "general-psp"


def verify_runtime_audience(data, audience):
    """Accidental QA/legacy-object barrier; not an authenticity/security signature."""
    if audience not in AUDIENCES:
        raise ValueError("unknown build audience: %r" % audience)
    if audience == "physical-psp" and b"PS2RC_PHYSICAL_PSP_GUARD_V1" not in data:
        from ps2rc.convert.steps import ConvertError
        raise ConvertError("eboot", "physical PSP guard marker missing from DATA.PSP", "rebuild the runtime for physical-psp")


def verify_pbp_audience(path, audience):
    """Inspect final DATA.PSP, never artwork or another PBP section."""
    from ps2rc.pbp import Pbp
    verify_runtime_audience(Pbp.read(path)["DATA.PSP"], audience)


def invalidate_audience(build_dir, audience, assets=None):
    if audience not in AUDIENCES:
        raise ValueError("unknown build audience: %r" % audience)
    root = Path(build_dir).resolve()
    stamp = root / "audience.txt"
    identity = audience
    if audience == "physical-psp":
        identity += " " + (hashlib.sha256(Path(assets).read_bytes()).hexdigest() if assets else "missing")
    old = stamp.read_text().strip() if stamp.exists() else None
    if old != identity:
        for name in ("hle", "cpp"):
            target = root / "obj" / name
            if target.is_symlink(): target.unlink()
            elif target.exists(): shutil.rmtree(target)
        root.mkdir(parents=True, exist_ok=True)
        stamp.write_text(identity + "\n")
    return old != identity


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("build_dir")
    ap.add_argument("audience", choices=AUDIENCES)
    ap.add_argument("--assets")
    ap.add_argument("--verify-pbp")
    args = ap.parse_args()
    if args.verify_pbp:
        verify_pbp_audience(args.verify_pbp, args.audience)
    else:
        invalidate_audience(args.build_dir, args.audience, args.assets)

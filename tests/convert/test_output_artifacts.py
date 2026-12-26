"""Output-format contracts: owned synthetic discs, no card or actual game data."""
import importlib
import os
from urllib.parse import unquote

import pytest

from ps2rc.convert.pipeline import Options
from test_manifest import env  # owned fake compiler/pack fixture


def fake_user_link(monkeypatch):
    from pathlib import Path
    from ps2rc.convert import build as bmod
    from test_psp_iso import prx

    def link(self):
        if getattr(self.opts, "link_mode", "exec") == "prx":
            a, b = "ps2rc_prx.elf", "ps2rc.prx"
            payload = prx() + b"PS2RC_PHYSICAL_PSP_GUARD_V1"
        else:
            a, b = "ps2rc.elf", "ps2rc_strip.elf"
            payload = b"\x7fELF" + bytes(60) + b"PS2RC_PHYSICAL_PSP_GUARD_V1"
        for name in (a, b):
            Path(self.bdir, name).write_bytes(payload)
        return str(Path(self.bdir, a)), str(Path(self.bdir, b))

    monkeypatch.setattr(bmod.Builder, "link", link)


def test_output_option_defaults_and_rejects_unknown_formats():
    assert getattr(Options("disc", "out"), "output_format", None) == "eboot"
    from ps2rc.convert import pipeline
    pipeline.OUTPUT_FORMATS = ("eboot",)              # as shipped (the fixture below opens the image writer)
    for fmt in ("iso", "cso"):
        with pytest.raises(ValueError, match="output format"):
            Options("disc", "out", output_format=fmt)


def test_bundle_identity_and_descriptor_are_stable_portable_and_bounded():
    assert importlib.util.find_spec("ps2rc.convert.bundle"), "native bundle metadata generator missing"
    from ps2rc.convert.bundle import identity, descriptor
    info = identity("EXAMPLE", "TEST-00001", "1.00", "a" * 64)
    assert info["state_id"] == "12adad6ded2199b4896e93a463deb05d"
    assert info["game_name"] == "P2RC12ADAD6D"
    assert info["key"] == "2da91f6826c0065524be9707b0254077"
    assert info["game_id"] == "PS2RC:12adad6ded2199b4896e93a463deb05d04368246e4ee08278b1ddf7b"
    assert len(info["game_id"].encode()) == 62
    raw = descriptor(info, "Own title / \u0442\u0435\u0441\u0442", "ms0:/PSP/GAME/PS2RC_TEST00001/")
    fields = dict(line.split("=", 1) for line in raw.decode("ascii").splitlines())
    assert fields["schema"] == "1"
    assert unquote(fields["title"]) == "Own title / \u0442\u0435\u0441\u0442"
    assert unquote(fields["game_id"]) == info["game_id"]
    assert unquote(fields["legacy"]) == "ms0:/PSP/GAME/PS2RC_TEST00001/"
    assert identity("EXAMPLE", "TEST-00001", "1.01", "a" * 64)["state_id"] != info["state_id"]


def test_iso_output_is_real_and_shares_eboot_save_identity(env, monkeypatch):
    from pathlib import Path
    from ps2rc.convert import manifest as mf
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.psp_iso import inspect_iso, read_iso_file
    source, repo, out = env
    fake_user_link(monkeypatch)
    eboot = Conversion(Options(source, out, repo=repo, prx="skip", movies="skip", title="Owned title")).run()
    iso = Conversion(Options(source, out, repo=repo, prx="skip", movies="skip", title="Owned title",
                             output_format="iso")).run()
    assert iso.get("artifact_type") == "iso"
    assert iso["artifact_path"] == str(Path(out, "PS2RC_SLES12345.iso"))
    report = inspect_iso(iso["artifact_path"])
    assert report["manifest"]["title"] == "Owned title"
    assert "disc/CONFIG.INI" in report["mapping"]
    assert "BOOT.CFG" in report["mapping"] and "SAVEICON.PNG" in report["mapping"]
    boot = read_iso_file(iso["artifact_path"], "PSP_GAME/USRDIR/BOOT.CFG")
    assert boot == Path(eboot["folder"], "BOOT.CFG").read_bytes()
    assert mf.load(iso["artifact_path"])["options"]["output_format"] == "iso"
    assert mf.verify_folder(iso["artifact_path"]).ok
    assert mf.load(eboot["folder"])["options"]["output_format"] == "eboot"


def test_cli_has_no_image_output():
    from ps2rc.convert.__main__ import parser
    with pytest.raises(SystemExit):
        parser().parse_args(["disc.iso", "--out", "out", "--output-format", "iso"])


def test_iso_resume_uses_allowlist_and_update_preserves_format_title_and_settings(env, monkeypatch):
    from pathlib import Path
    from ps2rc.convert import manifest as mf
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.psp_iso import inspect_iso, read_iso_file
    source, repo, out = env
    fake_user_link(monkeypatch)
    first = Conversion(Options(source, out, repo=repo, output_format="iso", movies="skip", prx="skip",
                               title="Kept title", settings={"draw_distance": "70"})).run()
    image = Path(first["artifact_path"])
    before = image.read_bytes()
    stage = Path(first["folder"])
    (stage / "memcard").mkdir()
    (stage / "memcard/private.bin").write_bytes(b"PRIVATE FIXTURE")
    (stage / "session.log").write_bytes(b"PRIVATE LOG FIXTURE")
    (stage / "disc/unselected.bin").write_bytes(b"NOT SELECTED")
    again = Conversion(Options(source, out, repo=repo, output_format="iso", movies="skip", prx="skip",
                               title="Kept title", settings={"draw_distance": "70"})).run()
    assert image.read_bytes() == before
    assert again["artifact_type"] == "iso"
    assert b"PRIVATE FIXTURE" not in before and b"PRIVATE LOG FIXTURE" not in before and b"NOT SELECTED" not in before
    kept = mf.load(str(image))["bundle"]
    pack = Path(repo, "games/SLES-12345_v1.00/cfg/player_en.cfg")
    pack.write_text(pack.read_text() + "\n# new template revision\n")
    assert mf.plan_update(str(image), repo=repo).needs_disc
    updated = Conversion(Options(source, out, repo=repo, folder=str(image), update=True,
                                 output_format="eboot", prx="skip", movies="skip")).run()
    assert updated["artifact_type"] == "iso" and updated["artifact_path"] == str(image)
    report = inspect_iso(str(image))
    assert report["manifest"]["title"] == "Kept title"
    config = "PSP_GAME/USRDIR/" + report["mapping"]["test.cfg"]
    assert b"draw_distance=70" in read_iso_file(str(image), config)
    assert mf.load(str(image))["bundle"] == kept
    assert not mf.plan_update(str(image), repo=repo).needs_disc
    no_disc = Conversion(Options(None, out, repo=repo, folder=str(image), update=True)).run()
    assert no_disc["artifact_type"] == "iso" and no_disc["update"]["written"] == 0


def test_iso_artifact_path_cannot_escape_output(env, monkeypatch):
    from pathlib import Path
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    source, repo, out = env
    fake_user_link(monkeypatch)
    outside = Path(out).parent / "outside.iso"
    with pytest.raises(ConvertError, match="within the selected output"):
        Conversion(Options(source, out, repo=repo, output_format="iso", artifact_path=str(outside))).run()
    assert not outside.exists()


@pytest.mark.skipif(os.name != "nt", reason="Windows drive validation")
def test_iso_artifact_on_another_drive_is_refused_as_an_output_error(env):
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    source, repo, out = env
    other = "Z" if os.path.splitdrive(out)[0].upper() != "Z:" else "Y"
    with pytest.raises(ConvertError, match="within the selected output"):
        Conversion(Options(source, out, repo=repo, output_format="iso", artifact_path=other + ":/outside.iso")).run()


def test_cli_completion_names_iso_destination(env, monkeypatch, capsys):
    from pathlib import Path
    from ps2rc.convert import pipeline
    from ps2rc.convert.__main__ import main
    source, _repo, out = env
    image = str(Path(out, "owned.iso"))

    class Done:
        def __init__(self, opts, progress):
            pass

        def run(self):
            return {"folder": "internal-staging-folder", "artifact_path": image, "artifact_type": "iso"}

    monkeypatch.setattr(pipeline, "Conversion", Done)
    assert main([source, "--out", out]) == 0
    text = capsys.readouterr().out
    assert image in text and "to ISO/" in text
    assert "internal-staging-folder" not in text


def test_iso_estimate_reserves_atomic_image_and_immutable_work_stage(env, monkeypatch):
    from ps2rc.convert import estimate as estmod
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    source, repo, out = env
    normal = Conversion(Options(source, out, repo=repo, estimate_only=True)).run()["estimate"]
    image = Conversion(Options(source, out, repo=repo, output_format="iso", estimate_only=True)).run()["estimate"]
    assert image.get("atomic_output") is True
    assert image["out_bytes"] > normal["out_bytes"] + 2 * estmod.EBOOT_BYTES
    assert image["work_bytes"] > normal["work_bytes"] + image["stage_bytes"]
    monkeypatch.setattr(estmod, "_present_bytes", lambda p: 10**12)
    monkeypatch.setattr(estmod.shutil, "disk_usage", lambda p: type("U", (), {"free": image["out_bytes"] - 1})())
    with pytest.raises(ConvertError, match="not enough free space"):
        estmod.check_disk(image, out, out + "_work")


def make_legacy_eboot(env, basename=None):
    from pathlib import Path
    from ps2rc.convert import manifest as mf
    from ps2rc.convert.pipeline import Conversion
    source, repo, out = env
    original = Conversion(Options(source, out, repo=repo, movies="skip", prx="skip", title="Preserved legacy title")).run()
    folder = Path(original["folder"])
    m = mf.load(str(folder))
    expected_identity = dict(m["bundle"])
    m.pop("bundle", None)
    m["options"].pop("output_format", None)
    for name in ("BOOT.CFG", "SAVEICON.PNG"):
        m["files"].pop(name)
        (folder / name).unlink()
    mf.write(str(folder), m)
    if basename:
        folder = folder.rename(folder.parent / basename)
    card = folder / "memcard/slot1/PROFILE"
    card.mkdir(parents=True)
    (card / "SAVE.DAT").write_bytes(b"owned legacy save\0\x81\xff")
    (card / "SAVE.BAK").write_bytes(b"owned older backup\0")
    os.utime(card / "SAVE.DAT", ns=(1_700_000_001_000_000_000, 1_700_000_002_000_000_000))
    (folder / "test.cfg").write_text((folder / "test.cfg").read_text().replace("draw_distance=40", "draw_distance=75"))
    return folder, expected_identity


def tree_snapshot(folder):
    root_stat = folder.stat()
    result = {".": (None, root_stat.st_mtime_ns, root_stat.st_mode)}
    for p in folder.rglob("*"):
        data = p.read_bytes() if p.is_file() else None
        st = p.stat()
        result[p.relative_to(folder).as_posix()] = (data, st.st_mtime_ns, st.st_mode)
    return result


@pytest.mark.parametrize("basename", ["PS2RC_RENAMED", "Renamed Own Game"])
def test_legacy_eboot_update_rebuilds_before_enabling_native_migration(env, monkeypatch, basename):
    from pathlib import Path
    from ps2rc.convert import build as bmod, manifest as mf
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import Progress
    from ps2rc.pbp import Pbp
    source, repo, out = env
    folder, expected_identity = make_legacy_eboot(env, basename)
    legacy_roots = [folder / "memcard", folder / "disc/legacy-card", folder / "movies/legacy-card"]
    for card in legacy_roots[1:]:
        card.mkdir(parents=True)
        (card / "OWN_SAVE.DAT").write_bytes(b"preserved custom card source\x00\xff")
        os.utime(card / "OWN_SAVE.DAT", ns=(1_700_000_003_000_000_000, 1_700_000_004_000_000_000))
    before = [tree_snapshot(card) for card in legacy_roots]
    # Older manifests could accidentally classify a custom card under disc/ or
    # movies/ as generated game data; even a stale checksum must not authorize deletion.
    old_manifest = mf.load(str(folder))
    unmanaged = []
    for card in legacy_roots[1:]:
        rel = (card / "OWN_SAVE.DAT").relative_to(folder).as_posix()
        unmanaged.append(rel)
        old_manifest["files"][rel] = {"kind": "game_data", "size": (card / "OWN_SAVE.DAT").stat().st_size,
                                       "sha256": "0" * 64, "md5": "0" * 32}
    mf.write(str(folder), old_manifest)
    plan = mf.plan_update(str(folder), source=source, repo=repo, prx="skip", movies="skip")
    assert all(any(a[0] == rel and a[1] == "keep" for a in plan.actions) for rel in unmanaged)
    old_link = bmod.Builder.link

    def rebuilt_link(self):
        old_link(self)
        for name in ("ps2rc.elf", "ps2rc_strip.elf"):
            p = Path(self.bdir, name)
            p.write_bytes(p.read_bytes() + b"REBUILT_NATIVE_RUNTIME")

    monkeypatch.setattr(bmod.Builder, "link", rebuilt_link)
    progress, events = Progress(), []
    progress.listeners.append(events.append)
    updated = Conversion(Options(source, out, repo=repo, folder=str(folder), update=True,
                                 output_format="iso", movies="skip", prx="skip"), progress).run()
    assert updated["artifact_type"] == "eboot"
    assert (folder / "BOOT.CFG").exists() and (folder / "SAVEICON.PNG").exists()
    fields = dict(ln.split("=", 1) for ln in (folder / "BOOT.CFG").read_text().splitlines())
    assert unquote(fields["legacy"]) == "ms0:/PSP/GAME/" + basename + "/"
    assert unquote(fields["game_id"]) == expected_identity["game_id"]
    data = Pbp.read(str(folder / "EBOOT.PBP"))
    assert b"REBUILT_NATIVE_RUNTIME" in data["DATA.PSP"]
    assert (folder / "SAVEICON.PNG").read_bytes() == data["ICON0.PNG"]
    ran = {ev[1] for ev in events if ev[0] == "done" and not ev[3]}
    assert {"prepare", "compile", "link", "eboot", "stage"} <= ran
    assert [tree_snapshot(card) for card in legacy_roots] == before
    assert "draw_distance=75" in (folder / "test.cfg").read_text()
    assert mf.load(str(folder))["bundle"]["game_id"] == expected_identity["game_id"]
    # A second converter update can happen before the user launches the PSP.
    selected = folder.with_name(folder.name.upper()) if os.name == "nt" else folder
    Conversion(Options(source, out, repo=repo, folder=str(selected), update=True, movies="skip", prx="skip")).run()
    assert [tree_snapshot(card) for card in legacy_roots] == before
    assert mf.load(str(folder))["bundle"]["legacy"] == "ms0:/PSP/GAME/" + basename + "/"
    assert not any("legacy-card" in path or path.startswith("memcard/") for path in mf.load(str(folder))["files"])


def test_old_eboot_plan_and_discless_update_require_rebuild(env):
    from ps2rc.convert import manifest as mf
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    _source, repo, out = env
    folder, _ = make_legacy_eboot(env)
    before = tree_snapshot(folder)
    plan = mf.plan_update(str(folder), repo=repo)
    assert plan.needs_disc and any(a[0] == "EBOOT.PBP" and a[1] == "rebuild" for a in plan.actions)
    with pytest.raises(ConvertError, match="disc image"):
        Conversion(Options(None, out, repo=repo, folder=str(folder), update=True)).run()
    assert tree_snapshot(folder) == before and not (folder / "BOOT.CFG").exists()


def test_unowned_custom_folder_is_refused_before_writes(env):
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    source, repo, out = env
    folder, _ = make_legacy_eboot(env, "OTHER_PROJECT")
    (folder / "ps2rc_manifest.json").unlink()
    before = tree_snapshot(folder)
    work = folder.parent / "never_created_work"
    with pytest.raises(ConvertError, match="manifest-owned"):
        Conversion(Options(source, out, repo=repo, folder=str(folder), update=True, work=str(work))).run()
    assert tree_snapshot(folder) == before and not work.exists()


def test_descriptor_self_root_exception_requires_explicit_owned_context():
    from ps2rc.convert.bundle import identity, descriptor
    info = identity("EXAMPLE", "EXAMPLE", "1.00", "a" * 64)
    path = "ms0:/PSP/GAME/Renamed Own Game/"
    with pytest.raises(ValueError, match="legacy"):
        descriptor(info, "Own game", path)
    fields = dict(ln.split("=", 1) for ln in descriptor(info, "Own game", path, self_legacy=True).decode().splitlines())
    assert unquote(fields["legacy"]) == path


def test_iso_damaged_disc_data_is_repaired_without_losing_settings(env, monkeypatch):
    from pathlib import Path
    from ps2rc.convert import manifest as mf
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.psp_iso import inspect_iso, read_iso_file
    source, repo, out = env
    fake_user_link(monkeypatch)
    initial = Conversion(Options(source, out, repo=repo, output_format="iso", prx="skip", movies="skip",
                                 settings={"draw_distance": "80"}, title="Retained title")).run()
    path = Path(initial["artifact_path"])
    report = inspect_iso(str(path))
    logical = "PSP_GAME/USRDIR/" + report["mapping"]["disc/CONFIG.INI"]
    original_data = read_iso_file(str(path), logical)
    with path.open("r+b") as f:
        f.seek(report["entries"][logical]["lba"] * 2048)
        f.write(b"!")
    assert not mf.verify_folder(str(path)).ok
    Conversion(Options(source, out, repo=repo, folder=str(path), update=True, prx="skip", movies="skip")).run()
    repaired = inspect_iso(str(path))
    assert repaired["manifest"]["title"] == "Retained title"
    assert read_iso_file(str(path), "PSP_GAME/USRDIR/" + repaired["mapping"]["disc/CONFIG.INI"]) == original_data
    assert b"draw_distance=80" in read_iso_file(str(path), "PSP_GAME/USRDIR/" + repaired["mapping"]["test.cfg"])


@pytest.mark.parametrize("damaged", ["archive", "descriptor"])
def test_iso_resume_rechecks_same_size_cached_output_and_boot_descriptor(env, monkeypatch, damaged):
    from pathlib import Path
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.psp_iso import inspect_iso, read_iso_file
    source, repo, out = env
    fake_user_link(monkeypatch)
    opts = Options(source, out, repo=repo, output_format="iso", prx="skip", movies="skip", title="Cache proof")
    initial = Conversion(opts).run()
    image = Path(initial["artifact_path"])
    expected_boot = read_iso_file(str(image), "PSP_GAME/USRDIR/BOOT.CFG")
    if damaged == "archive":
        report = inspect_iso(str(image))
        name = "PSP_GAME/USRDIR/" + report["mapping"]["disc/CONFIG.INI"]
        with image.open("r+b") as f:
            f.seek(report["entries"][name]["lba"] * 2048)
            f.write(b"!")
    else:
        Path(initial["folder"], "BOOT.CFG").write_bytes(b"S" + expected_boot[1:])
    Conversion(opts).run()
    assert inspect_iso(str(image))
    assert read_iso_file(str(image), "PSP_GAME/USRDIR/BOOT.CFG") == expected_boot


@pytest.mark.parametrize("output_format", ["eboot", "iso"])
@pytest.mark.parametrize("chosen", [False, True], ids=["default", "chosen-cropped"])
def test_native_icon_is_exactly_the_final_game_icon(env, monkeypatch, output_format, chosen):
    from pathlib import Path
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.psp_iso import read_iso_file
    from ps2rc.pbp import Pbp, png
    source, repo, out = env
    fake_user_link(monkeypatch)
    icon = None
    if chosen:
        image = pytest.importorskip("PIL.Image").new("RGB", (96, 120), (20, 90, 170))
        icon = str(Path(out).parent / "chosen.png")
        image.save(icon)
    result = Conversion(Options(source, out, repo=repo, output_format=output_format, prx="skip", movies="skip",
                                icon0=icon, fit="cover")).run()
    game_icon = Pbp.read(str(Path(result["folder"], "EBOOT.PBP")))["ICON0.PNG"]
    assert game_icon, "the game's actual icon must exist before deriving native savedata media"
    assert png.info(game_icon)["width"] == 144 and png.info(game_icon)["height"] == 80
    assert Path(result["folder"], "SAVEICON.PNG").read_bytes() == game_icon
    if output_format == "iso":
        assert read_iso_file(result["artifact_path"], "PSP_GAME/ICON0.PNG") == game_icon
        assert read_iso_file(result["artifact_path"], "PSP_GAME/USRDIR/SAVEICON.PNG") == game_icon


@pytest.mark.parametrize("title", ["x" * 128, "\u044f" * 64, "bad\ttitle", "bad\x7ftitle"])
def test_descriptor_refuses_titles_the_runtime_cannot_decode(title):
    from ps2rc.convert.bundle import identity, descriptor
    with pytest.raises(ValueError, match="title"):
        descriptor(identity("EXAMPLE", "TEST", "1.00", "a" * 64), title)


@pytest.mark.parametrize("legacy", ["ms0:/PSP/GAME/OTHER/", "ms0:/PSP/GAME/PS2RC_A/../OTHER/",
                                    "ms0:/PSP/GAME/PS2RC_A//", "ms0:/PSP/GAME/PS2RC_" + "\u044f" * 120 + "/",
                                    "ms0:/PSP/GAME/PS2RC_A\\B/", "ms0:/PSP/GAME/PS2RC_bad\t/"])
def test_descriptor_refuses_unsupported_legacy_roots(legacy):
    from ps2rc.convert.bundle import identity, descriptor
    with pytest.raises(ValueError, match="legacy"):
        descriptor(identity("EXAMPLE", "TEST", "1.00", "a" * 64), "Accepted title", legacy)


def oversized_icon():
    import struct, zlib
    from ps2rc.pbp import placeholder
    raw = placeholder.icon0("OWN")
    data = b"Comment\0" + b"x" * (256 * 1024)
    chunk = b"tEXt" + data
    return raw[:-12] + struct.pack(">I", len(data)) + chunk + struct.pack(">I", zlib.crc32(chunk)) + raw[-12:]


@pytest.mark.parametrize("output_format", ["eboot", "iso"])
def test_native_icon_limit_is_checked_before_committing_output(env, monkeypatch, output_format):
    from pathlib import Path
    from ps2rc.convert.pipeline import Conversion
    from ps2rc.convert.steps import ConvertError
    source, repo, out = env
    fake_user_link(monkeypatch)
    icon = Path(out).parent / "oversized_icon.png"
    icon.write_bytes(oversized_icon())
    with pytest.raises(ConvertError, match="256 KiB"):
        Conversion(Options(source, out, repo=repo, output_format=output_format, icon0=str(icon),
                           prx="skip", movies="skip")).run()
    assert not Path(out, "PS2RC_SLES12345/EBOOT.PBP").exists()
    assert not Path(out, "PS2RC_SLES12345.iso").exists()

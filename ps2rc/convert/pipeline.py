"""One conversion: disc -> identify -> extract -> analysis -> translation -> extras -> modules -> prepare -> compile ->
link -> kernel PRX -> EBOOT -> stage -> movies -> verify. Each step is skipped when its record says its inputs are
unchanged and its outputs are still there (steps.StepRecord)."""
import json
import os
import shutil
import sys
import time

from . import VERSION, default_folder, repo_root
from . import cfgfile
from . import hostpaths
from . import disc as discmod
from . import manifest as mf
from . import modules as modmod
from .build import BuildOptions, Builder
from .audience import AUDIENCES, resolve_audience
from .estimate import estimate, check_disk
from .identify import IdentifyError, identify
from .recipe import Recipe, RecipeError
from .stage import README, Md5Cache, Stager, write_cfg
from .steps import (ConvertError, Progress, StepRecord, fingerprint, run_logged, script_cmd, sha_file,
                    tree_hash)
from . import toolchain as tcmod
from .prebuilt import stores as prebuilt_stores

MB_PER_TRANSLATE_JOB = 1200     # memory of one translation worker (I: image + function set + analysis results)

STEPS = [("identify", "Identify the disc"), ("extract", "Read the boot program, overlays, disc map"),
         ("analysis", "Analyse the program (functions)"), ("translate", "Translate the program to C"),
         ("extras", "Overlay constructors, trap set"), ("modules", "Game modules from generators"),
         ("prepare", "Prepare the C units"), ("compile", "Compile (psp-gcc)"), ("link", "Link"),
         ("prx", "Kernel helper module"), ("eboot", "EBOOT.PBP with your menu assets"),
         ("stage", "Copy the game data into the PSP folder"), ("movies", "Movies"), ("verify", "Verify the folder")]


def code_hash(repo):
    """The translator and the pack's analysis scripts (a change re-runs the analysis / translation steps)."""
    parts = []
    for rel in ("src/ps2rc", "tests/phase3", "tests/phase4", "tests/phase4b", "tests/phase6psp",
                "tests/refbins.py", "ps2rc/pipeline", "ps2rc/analysis", "ps2rc/r5900", "ps2rc/vu", "ps2rc/backend_c.py",
                "ps2rc/ir.py", "ps2rc/image.py", "ps2rc/overlay.py", "ps2rc/bind.py", "ps2rc/pack.py"):
        parts.append(tree_hash(os.path.join(repo, rel), exts=(".py",)))
    parts.append(VERSION)
    return fingerprint(parts)


def runtime_fingerprint(repo, pack, profile=None, audience="general-psp", guard_assets=None, output_format="eboot"):
    """What the program is built from: the translator, the runtime sources, the pack (its files and recipe; not its
    tests). Stored in the folder's manifest: a different value = the update rebuilds the program."""
    return fingerprint(code_hash(repo), [tree_hash(os.path.join(repo, d)) for d in
                                         ("hle", "runtime", "audio", "psp_exc", "src/hle", "src/runtime",
                                          "lib")],
                       tree_hash(pack.dir, skip_dirs=("__pycache__", ".git", ".pytest_cache", "tests")), profile, audience,
                       output_format, "bundle-v1", tree_hash(guard_assets or os.path.join(repo, "assets", "physical_guard_assets.h"))
                       if audience == "physical-psp" else None)


OUTPUT_FORMATS = ("eboot",)                          # the converter makes a game folder only (no ISO image)


class Options:
    def __init__(self, source, out, **kw):
        self.output_format = kw.get("output_format") or "eboot"
        if self.output_format not in OUTPUT_FORMATS:
            raise ValueError("unknown output format: %r" % self.output_format)
        self.artifact_path = kw.get("artifact_path")
        self.audience = kw.get("audience")
        if self.audience is not None and self.audience not in AUDIENCES:
            raise ValueError("unknown build audience: %r" % self.audience)
        self.guard_assets = kw.get("guard_assets")
        self.source = source
        self.out = out
        self.work = kw.get("work")
        self.pack = kw.get("pack")
        self.title = kw.get("title")
        self.icon0, self.icon1, self.pic0, self.pic1, self.snd0 = (kw.get(k) for k in ("icon0", "icon1", "pic0",
                                                                                       "pic1", "snd0"))
        self.fit = kw.get("fit", "cover")
        self.movies = kw.get("movies", "auto")              # auto | skip | convert
        self.audio = kw.get("audio", "all")                 # all | min | none
        self.jobs = kw.get("jobs") or os.cpu_count() or 4
        self.toolchain = kw.get("toolchain")
        self.toolchain_prefer = kw.get("toolchain_prefer")
        self.allow_docker_pull = kw.get("allow_docker_pull", False)
        self.layout = kw.get("layout")
        self.splash = kw.get("splash", False)
        self.build_num = kw.get("build_num", 0)
        self.iso_meta = kw.get("iso_meta", "synthetic")
        self.disc_id = kw.get("disc_id")
        self.translation = kw.get("translation")            # developer: reuse a translation folder
        self.restart = kw.get("restart", False)
        self.cfg = kw.get("cfg") or []
        self.ffmpeg = kw.get("ffmpeg")
        self.manifest = kw.get("manifest", True)
        self.estimate_only = kw.get("estimate_only", False)
        self.prx = kw.get("prx", "build")                   # build | skip | <path of a ready ps2rc_exc.prx>
        self.stop_after = kw.get("stop_after")
        self.repo = kw.get("repo")                          # tests / development: another checkout
        self.allow_gpl_libs = kw.get("allow_gpl_libs", False)
        self.cold_opt = kw.get("cold_opt", "")             # "" / "O1" / "Os": cold functions at a cheaper level
        self.prebuilt = kw.get("prebuilt")                 # an extra prebuilt object store
        self.lang = kw.get("lang")                         # language of the player's settings file (None: the pack's
        #                                                    default; an update keeps the folder's)
        self.dev_cfg = kw.get("dev_cfg", True)             # also write the developer / run options file
        self.settings = dict(kw.get("settings") or {})     # player settings {name: value} put on the template's lines
        self.update = kw.get("update", False)              # update / repair an existing folder (keeps the player's
        #                                                    settings and saves, rewrites only what is missing,
        #                                                    damaged or out of date)
        self.dry_run = kw.get("dry_run", False)            # update: only list what would change
        self.verify_writes = kw.get("verify_writes")       # read every written file back (None: on for an update)
        self.force = kw.get("force", False)                # update: allow another game version than the folder's
        self.clean_work = kw.get("clean_work", False)      # remove the whole work folder after a finished run
        self.profile = kw.get("profile")                   # pack build profile (None: the pack's default)
        self.folder = kw.get("folder")                     # the PSP folder itself (default: OUT/PS2RC_<serial>)


class Conversion:
    def __init__(self, opts, progress=None):
        self.o = opts
        self.p = progress or Progress()
        self.repo = os.path.abspath(opts.repo) if getattr(opts, "repo", None) else repo_root()
        self.result = {}

    # --- environment for the checkout's scripts -------------------------------------------------------------------
    def _setup_env(self, pack_name):
        o = self.o
        self.work = os.path.abspath(o.work) if o.work else hostpaths.default_work(o.out)
        if not hostpaths.ansi_safe(self.work):
            raise ConvertError("path", "the work folder %s has letters this Windows cannot pass to the PSP toolchain"
                               % self.work, "give --work with a folder whose path has only plain letters (A-Z), "
                               "digits and spaces, e.g. a folder PS2RC_work at the top of a drive")
        self.temp_moved = hostpaths.safe_temp(self.work)    # the toolchain's LTO / assembler need an ASCII TEMP
        self.disc_dir = os.path.join(self.work, "disc")
        self.analysis = os.path.join(self.work, "analysis")
        for d in (self.work, self.disc_dir, self.analysis):
            os.makedirs(d, exist_ok=True)
        local = os.path.join(self.work, "local.toml")
        with open(local, "w", encoding="utf-8", newline="\n") as f:
            f.write("# written by the PS2RC converter: this conversion's folders\n[paths]\nwork = %s\nanalysis = %s\n"
                    "\n[defaults]\npack = %s\n\n[games.%s]\ndisc = %s\n"
                    % (json.dumps(self.work.replace("\\", "/")), json.dumps(self.analysis.replace("\\", "/")),
                       json.dumps(pack_name), json.dumps(pack_name), json.dumps(self.disc_dir.replace("\\", "/"))))
        env = {"PS2RC_WORK": self.work, "PS2RC_DISC": self.disc_dir, "PS2RC_ANALYSIS": self.analysis,
               "PS2RC_PACK": pack_name, "PS2RC_LOCAL": local, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
               "PYTHONUNBUFFERED": "1"}
        os.environ.update(env)                              # in-process pack path expansion uses the same values
        from ps2rc import config
        config._LOCAL = None
        self.env = dict(os.environ)
        self.env["PYTHONPATH"] = os.pathsep.join([os.path.join(self.repo, "src"), self.repo] +
                                                 ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH") else []))
        self.log = os.path.join(self.work, "logs", "convert.log")
        self.rec = StepRecord(self.work)
        if o.restart:
            for name, _t in STEPS:
                self.rec.forget(name)

    def _ctx(self):
        return {"work": self.work, "repo": self.repo, "disc": self.disc_dir, "analysis": self.analysis,
                "translation": self.translation}

    def _cmd(self, argv):
        a = [self.recipe.expand(x, self._ctx()) for x in argv]
        if a and a[0].endswith(".py"):                 # the script's folder on sys.path, also under the app's
            a = script_cmd(a[0], *a[1:])                 # isolated Python (steps.RUNSCRIPT)
        return a

    # --- the run -----------------------------------------------------------------------------------------------
    ENV_KEYS = ("PS2RC_WORK", "PS2RC_DISC", "PS2RC_ANALYSIS", "PS2RC_PACK", "PS2RC_LOCAL", "PYTHONIOENCODING",
                "PYTHONUTF8", "PYTHONUNBUFFERED", "TEMP", "TMP")

    def run(self):
        """The whole conversion; this process's environment is restored afterwards (the GUI may run several)."""
        saved = {k: os.environ.get(k) for k in self.ENV_KEYS}
        try:
            return self._run()
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            try:
                from ps2rc import config
                config._LOCAL = None
            except Exception:
                pass
            disc = getattr(self, "disc", None)
            if disc is not None:
                disc.close()

    def _run(self):
        o, p = self.o, self.p
        self.native_upgrade_required = False
        self.migration_legacy = None
        self.preserve_legacy_sources = False
        t_all = time.time()
        if not hostpaths.is_ascii(self.repo):
            raise ConvertError("install_path", "the converter is in %s: its path has letters other than plain A-Z, "
                               "digits and spaces, and the PSP toolchain cannot work from there" % self.repo,
                               "move the whole converter folder to a plain path, e.g. PS2RC_Converter at the top "
                               "of a drive, and start "
                               "it from there")
        if o.update and o.folder:
            from . import artifacts
            previous = mf.load(o.folder)
            if previous:
                o.output_format = (previous.get("options") or {}).get("output_format", "eboot")
            if artifacts.is_iso(o.folder):
                if previous is None:
                    raise ConvertError("update", "the ISO has no supported PS2RC converter manifest")
                self.previous_iso = os.path.abspath(o.folder)
                o.output_format = "iso"
                if not (o.source and os.path.exists(o.source)):
                    plan = artifacts.plan_update(self.previous_iso, progress=p, repo=self.repo,
                                                 audience=o.audience, guard_assets=o.guard_assets)
                    if o.dry_run:
                        return {"plan": plan.to_dict(), "plan_text": plan.text(), "plan_obj": plan,
                                "report": plan.report.to_dict()}
                    if plan.needs_disc or o.settings or o.cfg or o.title:
                        raise ConvertError("update", "this ISO update needs the disc image",
                                           "give your PS2 disc image; the previous ISO remains unchanged")
                    return {"folder": os.path.dirname(self.previous_iso), "artifact_path": self.previous_iso,
                            "artifact_type": "iso", "update": {"written": 0, "rewritten": 0, "discless": True,
                                                                   "report": plan.report.to_dict()}}
        if o.update and not (o.source and os.path.exists(o.source)):
            return self._run_discless()                     # repair without the disc image (cfg files only)
        dev_analysis = None
        try:
            from ps2rc import config
            dev_analysis = config.analysis_dir()            # the checkout's own analysis dir (before isolating)
        except Exception:
            pass
        # 1 identify (always: cheap, and it decides the pack)
        self._step_begin("identify")
        t0 = time.time()
        layout = o.layout
        self.disc = self._open_disc(layout, dev_analysis)
        try:
            ident = identify(self.disc, self.repo, o.pack)
        except IdentifyError as e:
            raise ConvertError(e.code, e.message, e.hint)
        self.ident, self.pack = ident, ident.pack
        self._preflight_legacy_upgrade()
        os.makedirs(o.out, exist_ok=True)                   # only for a disc that was accepted
        self._setup_env(self.pack.name)
        p.open_log(self.log)
        self.recipe = Recipe(self.pack, dev_analysis)
        self._resolve_audience()
        self.translation = os.path.abspath(o.translation) if o.translation else self.pack.path("build.translation")
        p.info("disc: %s (%s), %s version %s, %s; boot program %s, %d bytes, SHA-256 %s"
               % (self.disc.label, self.disc.kind, ident.serial, ident.version, ident.region, ident.boot,
                  ident.elf_size, ident.elf_sha256))
        p.info("game pack: %s (recipe sections: %s)" % (self.pack.name, ", ".join(
            "%s from %s" % (k, v) for k, v in self.recipe.source.items() if v)))
        if getattr(ident, "warning", None):
            p.warn(ident.warning)
        if not self.recipe.get("convert.translate"):
            raise ConvertError("pack", "pack %s has no conversion recipe ([convert] in pack.toml or convert.toml)"
                               % self.pack.name, "this pack cannot be converted by this converter version")
        self._setup_output()
        self.md5cache = Md5Cache(os.path.join(self.work, "stage_md5.json"))
        vw = o.verify_writes if o.verify_writes is not None else bool(o.update)
        self.stager = Stager(self.disc, self.recipe, self.folder_dir, p, self.md5cache, verify_writes=vw)
        self.code_hash = self._code_hash()
        self._step_end("identify", t0, False)
        if o.update or o.dry_run:
            plan = self._update_check()
            if o.dry_run:
                self.result.update(plan=plan.to_dict(), plan_text=plan.text(), report=plan.report.to_dict(),
                                   plan_obj=plan)
                p.info(plan.text())
                return self.result
        # toolchain + ffmpeg + estimates
        want = self.recipe.get("convert.build.psp_gcc")
        self.tc, tried = tcmod.detect(o.toolchain, o.toolchain_prefer, mount_root=self.work,
                                      allow_docker_pull=o.allow_docker_pull, log=p.info, want=want)
        for t in tried:
            p.log("toolchain search: " + t)
        root = getattr(self.tc, "root", None)
        if self.tc.kind == "native" and root and not hostpaths.is_ascii(root):
            raise ConvertError("install_path", "the PSP toolchain is in %s: its path has letters other than plain "
                               "A-Z, digits and spaces (its linker cannot open files there)" % root,
                               "move the converter folder (or --toolchain) to a plain path, e.g. PS2RC_Converter at "
                               "the top of a drive")
        if getattr(self, "temp_moved", None):
            p.info("TEMP for the toolchain: %s (the user's TEMP has letters the PSP linker cannot read)"
                   % self.temp_moved)
        if want and self.tc.version != want:
            p.warn("psp-gcc %s found, the pack was checked with %s: the program is built, its code differs from the "
                   "checked one" % (self.tc.version, want))
        self.ffmpeg = self._find_ffmpeg()
        est = estimate(self)
        p.info(est["text"])
        self.result["estimate"] = est
        check_disk(est, self.artifact_path if o.output_format == "iso" else self.folder_dir, self.work)
        if o.estimate_only:
            return self.result
        # 2..
        self._extract()
        self._analysis()                                   # the extras read the function lists too
        if self._stop("analysis"):
            return self.result
        if not o.translation:
            self._translate()
        else:
            p.warn("using the given translation %s (translation step skipped)" % self.translation)
        if self._stop("translate"):
            return self.result
        self._extras()
        if self._stop("extras"):
            return self.result
        gens = self._modules()
        bopts = self._build_options()
        self.builder = Builder(self.repo, self.pack, os.path.join(self.work, "build"), self.tc, bopts, p, self.env,
                               os.path.join(self.work, "logs", "build.log"))
        self.builder.generated = gens
        self._prepare(bopts)
        if self._stop("prepare"):
            return self.result
        self._compile(bopts)
        if self._stop("compile"):
            return self.result
        elf, strip = self._link()
        if self._stop("link"):
            return self.result
        prx = self._prx()
        eboot = self._eboot(strip)
        if self._stop("eboot"):
            return self.result
        self._stage(eboot, prx)
        self._movies()
        self._verify()
        if o.output_format == "iso":
            self._package_iso()
        total = time.time() - t_all
        artifact = self.artifact_path if o.output_format == "iso" else self.folder_dir
        p.info("DONE in %.0f s. Copy %s to %s on the memory stick." % (
            total, artifact, "ISO/" if o.output_format == "iso" else "PSP/GAME/"))
        self.result.update(folder=self.folder_dir, artifact_path=artifact, artifact_type=o.output_format, seconds=total)
        with open(os.path.join(self.work, "result.json"), "w") as f:
            json.dump(self.result, f, indent=1, default=str)
        self._clean_work()
        return self.result

    def _setup_output(self):
        """Choose a real output artifact; ISO data lives only in an owned work stage."""
        from . import artifacts
        o = self.o
        if o.update and not o.folder:
            candidate = self._default_folder_dir()
            previous = mf.load(candidate)
            if previous:
                o.folder = candidate
                o.output_format = (previous.get("options") or {}).get("output_format", "eboot")
            elif os.path.isdir(o.out):
                for name in sorted(os.listdir(o.out)):
                    path = os.path.join(o.out, name)
                    m = mf.load(path) if artifacts.is_iso(path) else None
                    if m and ((m.get("game") or {}).get("serial"), (m.get("game") or {}).get("version")) == (
                            self.ident.serial, self.ident.version):
                        self.previous_iso, o.folder, o.output_format = os.path.abspath(path), path, "iso"
                        break
        if o.output_format == "eboot":
            self.folder_dir = os.path.abspath(o.folder) if o.folder else self._default_folder_dir()
            self.folder = os.path.basename(self.folder_dir)
            self.artifact_path = self.folder_dir
            return
        import hashlib
        out = os.path.realpath(os.path.abspath(o.out))
        serial = self.ident.serial or self.pack.get("id.serial")
        path = getattr(self, "previous_iso", None) or o.artifact_path or o.folder or os.path.join(out, default_folder(serial) + ".iso")
        if not os.path.isabs(path):
            path = os.path.join(out, path)
        path = os.path.realpath(os.path.abspath(path))
        try:
            within_output = os.path.commonpath((out, path)) == out
        except ValueError:                                  # different Windows drives
            within_output = False
        if not path.lower().endswith(".iso") or not within_output or os.path.isdir(path):
            raise ConvertError("output", "ISO artifact_path must be an .iso file within the selected output directory")
        if o.clean_work:
            try:
                within_work = os.path.commonpath((os.path.realpath(self.work), path)) == os.path.realpath(self.work)
            except ValueError:
                within_work = False
            if within_work:
                raise ConvertError("output", "ISO output cannot be inside a work directory selected for --clean-work")
        self.iso_replace = bool(o.update)
        if os.path.exists(path) and not o.update:
            old = mf.load(path)
            game = (old or {}).get("game") or {}
            if (game.get("serial"), game.get("version"), ((old or {}).get("disc") or {}).get("boot_sha256")) != (
                    self.ident.serial, self.ident.version, self.ident.elf_sha256):
                raise ConvertError("output", "the ISO already exists: %s" % path,
                                   "choose another artifact name or use update for an existing PS2RC image")
            self.iso_replace = True
        self.artifact_path = path
        tag = hashlib.sha256(path.encode("utf-8")).hexdigest()[:16]
        self.folder_dir = os.path.join(self.work, "iso_stage", tag)
        self.folder = os.path.splitext(os.path.basename(path))[0]
        if getattr(self, "previous_iso", None):
            try:
                artifacts.preserved_settings(self.previous_iso, self.folder_dir)
            except (OSError, ValueError) as e:
                raise ConvertError("update", str(e), "the previous ISO is preserved; checked settings are required") from e

    def _legacy_folder_locator(self, folder, previous):
        name = os.path.basename(os.path.normpath(folder))
        owned = bool(previous and isinstance(previous.get("converter"), str) and
                     isinstance(previous.get("pack"), dict) and previous["pack"].get("name"))
        if (not name or name in (".", "..") or any(ord(c) < 32 or ord(c) == 127 or c in ":/\\" for c in name)):
            raise ConvertError("migration", "invalid legacy game-folder component")
        if not name.startswith("PS2RC_") and not owned:
            raise ConvertError("migration", "automatic migration of a renamed folder requires a manifest-owned PS2RC game folder")
        legacy = "ms0:/PSP/GAME/" + name + "/"
        try:
            if len((legacy + "EBOOT.PBP").encode("utf-8")) >= 256:
                raise ValueError("the PSP executable path would exceed its supported length")
        except (UnicodeError, ValueError) as e:
            raise ConvertError("migration", str(e)) from e
        return legacy, owned

    def _preflight_legacy_upgrade(self):
        """Read-only preflight before creating work/output files; keep legacy data in place."""
        if not self.o.update:
            return
        from . import artifacts
        folder = os.path.abspath(self.o.folder) if self.o.folder else self._default_folder_dir()
        if artifacts.is_iso(folder) or not os.path.isdir(folder):
            return
        previous = mf.load(folder)
        if (previous or {}).get("options", {}).get("output_format", "eboot") == "iso":
            return
        self.preserve_legacy_sources = True
        if not (previous or {}).get("bundle"):
            self.migration_legacy, _owned = self._legacy_folder_locator(folder, previous)
            self.native_upgrade_required = True

    def _bundle_enabled(self):
        # Owner: every new or updated runtime automatically offers native migration.
        return True

    def _bundle_files(self, eboot):
        if not self._bundle_enabled():
            return {}
        from . import bundle
        from ps2rc.pbp import Pbp, Sfo
        p = Pbp.read(eboot)
        title = Sfo.parse(p["PARAM.SFO"]).get("TITLE")
        serial = self.ident.serial or self.pack.get("id.serial")
        self._check_bundle_icon(p)
        legacy = "ms0:/PSP/GAME/" + default_folder(serial) + "/"
        self_legacy = False
        if self.o.update and self.o.output_format == "eboot":
            previous = getattr(self, "old_manifest", None) or {}
            if previous.get("bundle"):
                legacy = previous["bundle"].get("legacy") or legacy
            elif self.migration_legacy:
                legacy = self.migration_legacy
            current, owned = self._legacy_folder_locator(self.folder_dir, previous)
            # Match runtime/FAT ASCII folding, without changing UTF-8 spelling.
            self_legacy = owned and isinstance(legacy, str) and legacy.encode("utf-8").lower() == current.encode("utf-8").lower()
        try:
            self.bundle_info = bundle.identity(self.pack.name, serial, self.ident.version, self.ident.elf_sha256)
            boot = bundle.descriptor(self.bundle_info, title, legacy, self_legacy=self_legacy)
            self.bundle_info["legacy"] = legacy
        except ValueError as e:
            raise ConvertError("bundle", str(e), "choose a valid title and supported legacy game locator") from e
        return {"BOOT.CFG": boot, "SAVEICON.PNG": p["ICON0.PNG"]}

    def _check_bundle_icon(self, p):
        if self._bundle_enabled() and (not p["ICON0.PNG"] or len(p["ICON0.PNG"]) > 256 * 1024):
            raise ConvertError("assets", "native savedata requires the final game ICON0.PNG to be nonempty and at most 256 KiB",
                               "choose a smaller game icon; game and savedata icons must remain byte-identical")

    def _iso_asset_names(self):
        names = {n for n in self._expected_files() if not n.startswith("movies/")} | {"BOOT.CFG", "SAVEICON.PNG"}
        missing = [n for n in names if n != "ps2rc_exc.prx" and
                   not os.path.isfile(os.path.join(self.folder_dir, n.replace("/", os.sep)))]
        if missing:
            raise ConvertError("iso", "required immutable package assets missing: " + ", ".join(sorted(missing)[:8]))
        # Only the movie converter's explicit names, not an arbitrary output-folder walk.
        if self._movies_planned():
            for name in self.recipe.get("stage.movies", []):
                stem = os.path.splitext(os.path.basename(name))[0]
                for ext in (".pmf", ".wav"):
                    names.add("movies/" + stem + ext)
        return {n for n in names if os.path.isfile(os.path.join(self.folder_dir, n.replace("/", os.sep)))}

    def _package_iso(self):
        from . import psp_iso
        from .audience import verify_pbp_audience, verify_runtime_audience
        from ps2rc.pbp import Pbp, Sfo
        pbp = os.path.join(self.folder_dir, "EBOOT.PBP")
        verify_pbp_audience(pbp, self.o.audience)
        p = Pbp.read(pbp)
        psp_iso.validate_prx(p["DATA.PSP"])
        sfo = Sfo.parse(p["PARAM.SFO"])
        assets = []
        for name in sorted(self._iso_asset_names()):
            role = ("descriptor" if name == "BOOT.CFG" else "saveicon" if name == "SAVEICON.PNG" else
                    "boot" if name == "EBOOT.PBP" or name == self.ident.boot else
                    "disc" if name.startswith("disc/") else "movie" if name.startswith("movies/") else
                    "module" if name.endswith(".prx") else "config" if name in self._cfg_files(self._movies_planned()) else
                    "metadata")
            assets.append(psp_iso.Asset(name, os.path.join(self.folder_dir, name.replace("/", os.sep)), role))
        fp = fingerprint("psp-iso-v1", [(a.logical, sha_file(a.source), a.role) for a in assets],
                         self.o.audience, {k: v for k, v in self.package_manifest.items() if k != "written"})
        if self.rec.valid("iso", fp):
            try:
                result = psp_iso.inspect_iso(self.artifact_path)
                final = psp_iso.read_iso_file(self.artifact_path, "PSP_GAME/SYSDIR/EBOOT.BIN")
                verify_runtime_audience(final, self.o.audience)
                if final != p["DATA.PSP"]:
                    raise ValueError("cached ISO boot differs from selected PRX")
            except (OSError, ValueError, ConvertError):
                self.rec.forget("iso")
                self.p.warn("cached ISO failed verification; rebuilding from the checked stage")
            else:
                self.result["iso"] = {k: result[k] for k in ("bytes", "sha256", "profile")}
                return
        try:
            os.makedirs(os.path.dirname(self.artifact_path), exist_ok=True)
            result = psp_iso.build_iso(pbp, assets, self.artifact_path, disc_id=sfo.get("DISC_ID"),
                                      title=sfo.get("TITLE"), version=sfo.get("DISC_VERSION", "1.00"),
                                      system_version=sfo.get("PSP_SYSTEM_VER", "6.00"),
                                      extra_manifest={"conversion": self.package_manifest}, replace=self.iso_replace)
            final = psp_iso.read_iso_file(self.artifact_path, "PSP_GAME/SYSDIR/EBOOT.BIN")
            verify_runtime_audience(final, self.o.audience)
            if final != p["DATA.PSP"]:
                raise ValueError("final ISO boot differs from selected PRX")
        except (OSError, ValueError) as e:
            raise ConvertError("iso", str(e), "the previous image remains untouched") from e
        self.rec.save("iso", fp, [self.artifact_path], 0)
        self.result["iso"] = {k: result[k] for k in ("bytes", "sha256", "profile")}

    def _clean_work(self):
        """After a finished conversion: the work folder's pure temporaries go (the copies of the translation that
        prepare_gen reads, the movies taken from the disc); what makes a re-run or an update fast stays (step records,
        translation, objects). --clean-work removes the whole work folder."""
        import shutil as _sh
        if getattr(self.o, "clean_work", False):
            self.p.info("work folder %s removed (--clean-work)" % self.work)
            self.p.close()                                  # the log file lives there
            _sh.rmtree(self.work, ignore_errors=True)
            return
        freed = 0
        for rel in (os.path.join("build", "gen_prep"), "movies_src", "assets_prev"):
            d = os.path.join(self.work, rel)
            if os.path.isdir(d):
                for dp, _dn, fs in os.walk(d):
                    freed += sum(os.path.getsize(os.path.join(dp, f)) for f in fs)
                _sh.rmtree(d, ignore_errors=True)
        if freed:
            self.p.log("work folder: %.0f MB of temporary files removed; kept for a fast re-run: %s"
                       % (freed / 1e6, self.work))

    def _run_discless(self):
        """Update without the disc image: allowed when only the run options files are missing / out of date (the
        plan's actions without needs_disc). The folder's manifest names the game and the pack."""
        o, p = self.o, self.p
        from types import SimpleNamespace
        from .identify import list_packs
        folder = os.path.abspath(o.folder) if getattr(o, "folder", None) else None
        if not folder and o.out and os.path.isdir(o.out):
            for n in sorted(os.listdir(o.out)):
                from . import artifacts
                candidate = os.path.join(os.path.abspath(o.out), n)
                if artifacts.is_iso(candidate) and artifacts.load(candidate):
                    o.folder = candidate
                    return self._run()
                if os.path.isfile(os.path.join(o.out, n, mf.MANIFEST)):
                    folder = os.path.join(os.path.abspath(o.out), n)
                    break
        m = mf.load(folder) if folder else None
        if not m:
            raise ConvertError("update", "no disc image given and no converted folder with a manifest found%s"
                               % (" in %s" % (folder or o.out) if (folder or o.out) else ""),
                               "give the disc image of the game (.iso) - the update then rebuilds what is needed")
        name = (m.get("pack") or {}).get("name")
        pack = dict((n, pk) for n, pk in list_packs(self.repo) if not isinstance(pk, Exception)).get(name)
        if pack is None:
            raise ConvertError("update", "the game pack %s of %s is not in this converter" % (name, folder),
                               "use the converter version that made the folder, or give the disc image")
        g, d = m.get("game") or {}, m.get("disc") or {}
        self.pack, self.folder_dir, self.folder = pack, folder, os.path.basename(folder)
        self.ident = SimpleNamespace(serial=g.get("serial"), version=g.get("version"), region=g.get("region"),
                                     boot=d.get("boot") or "", elf_sha256=d.get("boot_sha256"))
        self.recipe = Recipe(pack, None)
        self._resolve_audience()
        self.old_manifest = m
        p.info("update without the disc image: %s (%s %s, made by converter %s)" % (
            folder, g.get("serial"), g.get("version"), m.get("converter")))
        rep = mf.verify_folder(folder, p)
        p.info(rep.text())
        oc = m.get("cfg") or {}
        files = self._cfg_texts(oc.get("lang"), oc.get("decisions") or {})
        exp = {r: (v.get("kind", "generated"), None) for r, v in m.get("files", {}).items()}
        import hashlib
        for nm, (text, kind) in files.items():
            exp[nm] = (kind, hashlib.sha256(text.encode("utf-8")).hexdigest())
        cur = {"converter": VERSION, "runtime": runtime_fingerprint(self.repo, pack, (m.get("options") or {})
                                                                    .get("profile"), o.audience, o.guard_assets)}
        plan = mf.plan_from(rep, exp, cur)
        plan.notes.append("no disc image given: only what needs no disc can be repaired")
        if o.dry_run:
            p.info(plan.text())
            self.result.update(plan=plan.to_dict(), plan_text=plan.text(), report=rep.to_dict(), plan_obj=plan)
            return self.result
        need = [a[0] for a in plan.actions if a[3]]
        if need:
            raise ConvertError("update", "this repair needs the disc image: %s" % ", ".join(need[:6]) +
                               (" and %d more" % (len(need) - 6) if len(need) > 6 else ""),
                               "give the disc image of the game (.iso)")
        work = os.path.join(hostpaths.default_work(o.out or os.path.dirname(folder)), "discless")
        os.makedirs(work, exist_ok=True)
        st = Stager(None, self.recipe, folder, p, Md5Cache(os.path.join(work, "stage_md5.json")), verify_writes=True)
        written = []
        for nm, (text, kind) in files.items():
            act = dict((a[0], a[1]) for a in plan.actions).get(nm, "keep")
            if act == "keep":
                continue
            if kind == "user":
                text = self._player_cfg_merged(nm, text)
            st.write_bytes(nm, text.encode("utf-8"))
            written.append(nm)
        for r, v in list(m["files"].items()):
            if r in written:
                sha, md5 = mf.hash_file(os.path.join(folder, r))
                v.update(size=os.path.getsize(os.path.join(folder, r)), sha256=sha, md5=md5)
        m["written"] = time.strftime("%Y-%m-%d %H:%M:%S")
        mf.write(folder, m)
        mf.write_md5_list(folder, m)
        p.info("update without the disc: %s written (%s)" % (len(written), ", ".join(written) or "nothing to do"))
        self.result.update(folder=folder, artifact_path=folder, artifact_type="eboot",
                           update={"written": st.written, "rewritten": st.rewritten,
                                                  "report": rep.to_dict(), "discless": True})
        return self.result

    def _cfg_texts(self, lang, decisions):
        """{name: (text, kind)} of the run options files from the pack's templates, the given language and the
        converter's earlier decisions (a repair without the disc: nothing is decided again)."""
        o = self.o
        cfg_name = self.pack.get("runtime.cfg") or "ps2rc.cfg"
        players, dev, default = cfgfile.pack_templates(self.pack)
        if not players:
            return {}
        lang = o.lang or lang or default
        if lang not in players:
            lang = default
        tpl = cfgfile.read_text(players[lang])
        settings = dict(decisions)
        settings.update({str(k): str(v) for k, v in o.settings.items()})
        text = cfgfile.render_player(tpl, settings)
        self.cfg_info = {"name": cfg_name, "lang": lang, "template_keys": cfgfile.keys(tpl), "decisions": decisions,
                         "dev": cfgfile.dev_name(cfg_name) if dev and o.dev_cfg else None}
        files = {cfg_name: (text, "user")}
        if dev and o.dev_cfg:
            files[cfgfile.dev_name(cfg_name)] = (cfgfile.read_text(dev), "generated")
        return files

    def _stop(self, name):
        if self.o.stop_after == name:
            self.p.info("stopped after step %s (--stop-after)" % name)
            return True
        return False

    def _open_disc(self, layout, dev_analysis):
        src = self.o.source
        if os.path.isdir(src) and not layout:
            # a folder: the layout comes from the pack whose disc this is (SYSTEM.CNF first, then [disc] layout)
            layout = self._pack_layout_for_dir(src, dev_analysis)
        try:
            return discmod.open_disc(src, layout)
        except discmod.DiscError as e:
            raise ConvertError("input", str(e), "choose the .iso image of your disc (or its root folder + a layout)")

    def _pack_layout_for_dir(self, src, dev_analysis):
        from .identify import list_packs
        from . import iso9660
        cnf_path = os.path.join(src, "SYSTEM.CNF")
        if not os.path.exists(cnf_path):
            for n in os.listdir(src):
                if n.upper() == "SYSTEM.CNF":
                    cnf_path = os.path.join(src, n)
        if not os.path.exists(cnf_path):
            raise ConvertError("not_ps2", "%s: no SYSTEM.CNF in this folder" % src, "choose the disc's root folder")
        boot = iso9660.boot_file(iso9660.parse_system_cnf(open(cnf_path, "rb").read()).get("BOOT2", ""))
        for _n, pk in list_packs(self.repo):
            if isinstance(pk, Exception):
                continue
            if iso9660.boot_file(pk.get("verify.system_cnf_boot2", "")).upper() == boot.upper():
                rel = Recipe(pk, dev_analysis).get("disc.layout")
                if rel:
                    path, dev = Recipe(pk, dev_analysis).pack_file(rel)
                    if path:
                        if dev:
                            self.p.warn("disc layout taken from the developer analysis folder: %s" % path)
                        return path
        raise ConvertError("input", "%s: a disc folder needs the disc's sector layout, and no pack has one for %s"
                           % (src, boot), "use the disc image (.iso), or give --layout FILE")

    def _default_folder_dir(self):
        """OUT/PS2RC_<serial> (the window's default too). An update without --folder whose OUT has no folder of that
        name takes the folder in OUT that the converter made from this disc (its manifest: the same serial and
        version), e.g. one an earlier version named after the pack."""
        out = os.path.abspath(self.o.out)
        d = os.path.join(out, default_folder(self.ident.serial or self.pack.get("id.serial")))
        if self.o.update and not os.path.isdir(d) and os.path.isdir(out):
            for n in sorted(os.listdir(out)):
                m = mf.load(os.path.join(out, n)) if os.path.isfile(os.path.join(out, n, mf.MANIFEST)) else None
                g = (m or {}).get("game") or {}
                if (g.get("serial"), g.get("version")) == (self.ident.serial, self.ident.version):
                    self.p.info("update: the folder made from this disc in %s is %s" % (out, n))
                    return os.path.join(out, n)
        return d

    def _cfg_moves(self):
        """[(old, new)]: the folder's run options files still under the pack's older name ([runtime] cfg_legacy)."""
        return cfgfile.cfg_moves(self.folder_dir, self.pack.get("runtime.cfg") or "ps2rc.cfg",
                                 self.pack.get("runtime.cfg_legacy"))

    def _runtime_fp(self):
        if getattr(self, "_rt_fp", None) is None:
            self._rt_fp = runtime_fingerprint(self.repo, self.pack, self._profile()[0], self.o.audience,
                                              self.o.guard_assets, output_format=self.o.output_format)
        return self._rt_fp

    def _expected_files(self):
        """{relpath: (kind, sha256 or None)} of what this conversion writes (sha known only for text it renders)."""
        exp = {}
        boot_name = self.pack.get("id.boot_elf") or os.path.basename(self.ident.boot)
        for r in ("EBOOT.PBP", "discmap.txt", "iso_meta.bin", "disc_files.txt", "README_PS2RC.txt"):
            exp[r] = ("generated", None)
        if self._bundle_enabled():
            exp.update({"BOOT.CFG": ("generated", None), "SAVEICON.PNG": ("generated", None)})
        exp[boot_name] = ("game_data", None)
        if self.o.prx != "skip":
            exp["ps2rc_exc.prx"] = ("generated", None)
        import hashlib
        for name, (text, kind) in self._cfg_files(self._movies_planned()).items():
            exp[name] = (kind, hashlib.sha256(text.encode("utf-8")).hexdigest())
        sel = self.stager.selection(self.o.audio if self.o.audio != "none" else None, self.ident.boot)
        for f in sel:
            exp["disc/" + f.rel] = ("game_data", None)
        if self._movies_planned():
            old = (getattr(self, "old_manifest", None) or {}).get("files", {})
            for r in old:
                if r.startswith("movies/"):
                    exp[r] = ("generated", None)
        return exp

    def _movies_planned(self):
        if not hasattr(self, "ffmpeg"):                  # the update check runs before the tool search
            self.ffmpeg = self._find_ffmpeg()
        ok, _why = self.movies_possible()
        return ok and self.o.movies != "skip"

    def _update_check(self):
        """Update / repair: check the existing folder against its manifest; damaged and missing files are written
        again by the stage (files that pass are trusted and not copied again). -> UpdatePlan."""
        p, fd = self.p, self.folder_dir
        self.old_manifest = mf.load(fd) if os.path.isdir(fd) else None
        old = self.old_manifest
        if old:
            g = old.get("game") or {}
            if (g.get("serial"), g.get("version")) != (self.ident.serial, self.ident.version) and not self.o.force:
                raise ConvertError("update", "the folder %s holds %s %s, this disc is %s %s" % (
                    fd, g.get("serial"), g.get("version"), self.ident.serial, self.ident.version),
                    "choose the disc the folder was made from, or another output folder (--force overwrites)")
            p.info("update: checking %d files of %s (made by converter %s) ..." % (len(old["files"]), fd,
                                                                                old.get("converter")))
        elif os.path.isdir(fd):
            p.info("update: %s has no manifest - every file is compared by size and written again where it differs"
                   % fd)
        rep = mf.verify_folder(fd, p) if os.path.isdir(fd) else mf.VerifyReport(fd, None)
        if old:
            p.info(rep.text())
        moves = self._cfg_moves()
        plan = mf.plan_from(rep, self._expected_files(), {"converter": VERSION, "runtime": self._runtime_fp()},
                            moves=moves)
        plan.notes.append(hostpaths.tools_line(self.repo, self.o.ffmpeg))
        if self.o.dry_run:
            return plan
        if self.native_upgrade_required:
            # Never attach a descriptor to an executable kept from an old runtime.
            for name in ("prepare", "compile", "link", "eboot", "stage"):
                self.rec.forget(name)
        if old:
            bad = set(rep.missing) | set(rep.corrupt)
            self.stager.trust = {os.path.normcase(os.path.abspath(os.path.join(fd, r.replace("/", os.sep))))
                                 for r in old["files"] if r not in bad}
            for r in rep.corrupt:                       # damaged copies go; the stage writes them again
                if self.preserve_legacy_sources:
                    continue
                if r in dict(moves):                    # an edited old-name file: kept as .old by the stage
                    continue
                try:
                    os.remove(os.path.join(fd, r.replace("/", os.sep)))
                except OSError:
                    pass
        self.rec.forget("stage")                        # the stage runs again (it keeps what is right); the movie
        #                                                 step's own record stays: intact movies are not re-encoded
        self.update_report = rep
        self.update_plan = plan
        return plan

    def _code_hash(self):
        return code_hash(self.repo)

    def _find_ffmpeg(self):
        """--ffmpeg, FFMPEG, the converter app's tools/ffmpeg/, the tree's tools/bin/ffmpeg/, PATH (hostpaths)"""
        return hostpaths.find_ffmpeg(self.repo, self.o.ffmpeg)

    # --- step helpers --------------------------------------------------------------------------------------------
    def _idx(self, name):
        return [n for n, _t in STEPS].index(name) + 1

    def _step_begin(self, name):
        self.p.check_cancel()
        self.p.emit("step", self._idx(name), len(STEPS), name, dict(STEPS)[name])

    def _step_end(self, name, t0, cached):
        self.p.emit("done", name, time.time() - t0, cached)

    def _cached(self, name, fp):
        self._step_begin(name)
        if self.rec.valid(name, fp):
            self.p.log("%s: unchanged since the last run (kept)" % name)
            self._step_end(name, time.time(), True)
            return True
        return False

    def _save(self, name, fp, outputs, t0, extra=None):
        self.rec.save(name, fp, outputs, time.time() - t0, extra)
        self._step_end(name, t0, False)

    # --- steps ---------------------------------------------------------------------------------------------------
    def _extract(self):
        d = self.disc
        boot_name = self.pack.get("id.boot_elf") or os.path.basename(self.ident.boot)
        overlays = list(self.pack.get("overlays.files", []) or [])
        listing = fingerprint([(f.lsn, f.size, f.iso) for f in d.files])
        fp = fingerprint("extract", self.ident.elf_sha256, boot_name, overlays, self.o.iso_meta, listing,
                         d.volume, VERSION)
        outs = [os.path.join(self.disc_dir, boot_name)] + [os.path.join(self.disc_dir, n) for n in overlays] + \
            [os.path.join(self.work, "discmap.txt"), os.path.join(self.work, "iso_meta.bin")]
        if self._cached("extract", fp):
            return
        t0 = time.time()
        f = d.find(self.ident.boot)
        d.copy_to(f, os.path.join(self.disc_dir, boot_name))
        for n in overlays:
            e = d.find(n)
            if e is None:
                raise ConvertError("extract", "overlay %s of the pack is not on the disc" % n)
            d.copy_to(e, os.path.join(self.disc_dir, n))          # named as the pack names it
        with open(outs[-2], "w", encoding="ascii", newline="\n") as fh:
            fh.write(d.discmap_text())
        try:
            meta = discmod.iso_meta(d, self.o.iso_meta)
        except discmod.DiscError as e:
            raise ConvertError("extract", str(e))
        with open(outs[-1], "wb") as fh:
            fh.write(meta)
        self.p.log("extract: %s + %d overlays; disc map %d files; ISO9660 metadata %s, sectors 0-%d"
                   % (boot_name, len(overlays), len(d.files), self.o.iso_meta, len(meta) // 2048 - 1))
        self._save("extract", fp, outs, t0)

    def _analysis(self):
        cmds = self.recipe.get("convert.analysis", [])
        outs = [self.recipe.expand(x, self._ctx()) for x in self.recipe.get("convert.analysis_outputs", [])]
        fp = fingerprint("analysis", self.ident.elf_sha256, self.code_hash, cmds,
                         [sha_file(os.path.join(self.disc_dir, n)) for n in self.pack.get("overlays.files", [])])
        self.fp_analysis = fp
        if self._cached("analysis", fp):
            return
        t0 = time.time()
        for c in cmds:
            run_logged(self._cmd(c), self.repo, self.env, os.path.join(self.work, "logs", "analysis.log"), self.p,
                       "analysis")
        missing = [x for x in outs if not os.path.exists(x)]
        if missing:
            raise ConvertError("analysis", "the analysis did not write %s" % ", ".join(missing))
        self._save("analysis", fp, outs, t0)

    def _pack_inputs_hash(self):
        h = []
        for key in ("build.hooks", "build.zones", "build.natives", "build.textpatch"):
            v = self.pack.path(key) if self.pack.get(key) else None
            h.append(tree_hash(v) if v else None)
        lay = self.pack.path("build.layout") if self.pack.get("build.layout") else None
        h.append(tree_hash(lay) if lay else None)
        h.append(tree_hash(os.path.join(self.pack.dir, "pack.toml")))
        h.append(tree_hash(os.path.join(self.pack.dir, "convert.toml")))
        local = os.path.join(self.pack.dir, "pack.private.toml")
        if os.path.exists(local):                          # a developer checkout's local additions
            h.append(tree_hash(local))
        return fingerprint(h)

    def _translate(self):
        cmd = self.recipe.get("convert.translate")
        fp = fingerprint("translate", getattr(self, "fp_analysis", None), self.code_hash, cmd,
                         self._pack_inputs_hash())
        if self._cached("translate", fp):
            return
        t0 = time.time()
        if os.path.isdir(self.translation):
            shutil.rmtree(self.translation)
        env = dict(self.env)
        # parallel narrowing + C emission (ps2rc.pipeline.parallel): every worker holds the program and the
        # analysis results (MB_PER_TRANSLATE_JOB each), so the count follows the free memory as well as the CPUs
        avail = tcmod._avail_mb_native()
        nj = max(1, min(int(self.o.jobs), (avail // MB_PER_TRANSLATE_JOB) if avail else int(self.o.jobs)))
        if os.environ.get("PS2RC_TRANSLATE_JOBS", "").isdigit():      # developer override (1 = the serial loops)
            nj = max(1, int(os.environ["PS2RC_TRANSLATE_JOBS"]))
        env["PS2RC_TRANSLATE_JOBS"] = str(nj)
        self.p.log("translate: %d processes" % nj)
        run_logged(self._cmd(cmd), self.repo, env, os.path.join(self.work, "logs", "translate.log"), self.p,
                   "translate")
        if not os.path.exists(os.path.join(self.translation, "stats.json")):
            raise ConvertError("translate", "the translation wrote no stats.json in %s" % self.translation)
        self._save("translate", fp, [self.translation], t0)

    def _extras(self):
        cmds = self.recipe.get("convert.extras", [])
        files = self.recipe.get("convert.analysis_files", [])
        srcs = []
        for rel in files:
            path, dev = self.recipe.pack_file(rel)
            if not path:
                raise ConvertError("pack", "pack %s: %s is missing" % (self.pack.name, rel),
                                   "the pack is incomplete")
            if dev:
                self.p.warn("%s taken from the developer analysis folder %s (not in the pack yet)" % (rel, path))
            srcs.append(path)
        fp = fingerprint("extras", getattr(self, "fp_analysis", None), self.code_hash, cmds,
                         [sha_file(s) for s in srcs], self.o.translation)
        outs = [self.recipe.expand(x, self._ctx()) for x in self.recipe.get("convert.extras_outputs", [])]
        if self._cached("extras", fp):
            return
        t0 = time.time()
        for s in srcs:
            shutil.copyfile(s, os.path.join(self.analysis, os.path.basename(s)))
        for c in cmds:
            run_logged(self._cmd(c), self.repo, self.env, os.path.join(self.work, "logs", "extras.log"), self.p,
                       "extras")
        self._save("extras", fp, outs, t0)

    def _modules(self):
        self._step_begin("modules")
        t0 = time.time()
        made = modmod.run(self.recipe, self.disc, self.work, self.repo, self.env,
                          os.path.join(self.work, "logs", "modules.log"), self.p, self._profile())
        self._step_end("modules", t0, False)
        return made

    def _resolve_audience(self):
        try:
            self.o.audience = resolve_audience(self.o.audience, self.pack.get("build.release_policy"))
        except ValueError as e:
            raise ConvertError("options", str(e), "check the selected pack policy and private QA audience") from e

    def _build_options(self):
        r = self.recipe
        return BuildOptions(audience=self.o.audience, guard_assets=self.o.guard_assets or os.path.join(self.repo, "assets", "physical_guard_assets.h"), profile=self._profile()[1], build_num=int(self.o.build_num), splash=bool(self.o.splash),
                            audio_model=bool(r.get("convert.build.audio_model", True)) and self.o.audio != "none",
                            alias=self.pack.get("build.alias") or r.get("convert.build.alias", "call"),
                            y_hdr=self.pack.get("build.y_hdr", r.get("convert.build.y_hdr", "")),
                            y_gen=self.pack.get("build.y_gen", r.get("convert.build.y_gen", "")), jobs=int(self.o.jobs),
                            allow_gpl_libs=bool(getattr(self.o, "allow_gpl_libs", False)),
                            cold_opt=getattr(self.o, "cold_opt", "") or "",
                            prebuilt=prebuilt_stores(getattr(self.o, "prebuilt", None)),
                            link_mode="prx" if self.o.output_format == "iso" else "exec")

    def _profile(self):
        """(name, table) of the pack build profile: Options.profile, else the pack's [convert] profile; None / "full"
        = the pack's whole build."""
        name = getattr(self.o, "profile", None) or self.recipe.get("convert.profile") or "full"
        tab = self.pack.get("profile.%s" % name) if name != "full" else {}
        if name != "full" and tab is None:
            raise ConvertError("options", "pack %s has no build profile %r" % (self.pack.name, name))
        tab = dict(tab or {})
        if self.o.audio == "none" or not self.recipe.get("convert.build.audio_model", True):
            if tab.get("generators") is not None:          # no sound model: its generator is not run either
                tab["generators"] = [g for g in tab["generators"] if not g.get("audio")]
            tab["audio_off"] = True
        return name, tab

    def _prepare(self, bopts):
        b = self.builder
        hle_hash = fingerprint([tree_hash(os.path.join(self.repo, d)) for d in
                                ("src/hle", "src/runtime", "src/audio", "src/texconv", "src/psp_exc", "hle", "runtime",
                                 "audio", "psp_exc", "lib")] + [tree_hash(self.pack.dir)])
        trans_state = tree_hash(os.path.join(self.translation, "stats.json"))
        extras = [tree_hash(self.pack.path(k)) for k in ("build.patch_dir", "build.trapset") if self.pack.get(k)]
        fp = fingerprint("prepare", trans_state, self.rec.path("translate"), extras, self.code_hash, hle_hash,
                         self._pack_inputs_hash(), bopts.to_dict(), [g[0] for g in b.generated],
                         [tree_hash(g[0]) for g in b.generated])
        self.fp_prepare = fp
        outs = [os.path.join(b.bdir, "gen"), os.path.join(b.bdir, "hle"), os.path.join(b.bdir, "prepare.json")]
        if self._cached("prepare", fp):
            return
        t0 = time.time()
        b.prepare(self.translation)
        self._save("prepare", fp, outs, t0)

    def _compile(self, bopts):
        b = self.builder
        fp = fingerprint("compile", self.fp_prepare, self.tc.kind, self.tc.version, bopts.to_dict())
        self.fp_compile = fp
        if self._cached("compile", fp):
            return
        t0 = time.time()
        built = b.compile()
        secs = time.time() - t0
        nj, reused = getattr(b, "used_jobs", bopts.jobs), getattr(b, "reused", 0)
        self.result["compile"] = {"units": len(built), "seconds": round(secs, 1), "jobs": nj, "prebuilt": reused,
                                  "toolchain": self.tc.description, "psp_gcc": self.tc.version}
        self.p.info("compile: %d units in %.0f s (-j%d, %s%s)" % (len(built), secs, nj, self.tc.kind,
                                                                   ", %d prebuilt" % reused if reused else ""))
        self._save("compile", fp, [os.path.join(b.bdir, "obj")], t0, {"compile": self.result["compile"]})

    def _link(self):
        b = self.builder
        mode = b.opts.link_mode
        fp = fingerprint("link", mode, self.fp_compile, tree_hash(os.path.join(b.bdir, "obj")), self.tc.description)
        elf = os.path.join(b.bdir, "ps2rc_prx.elf" if mode == "prx" else "ps2rc.elf")
        strip = os.path.join(b.bdir, "ps2rc.prx" if mode == "prx" else "ps2rc_strip.elf")
        self.fp_link = fp
        if self._cached("link", fp):
            return elf, strip
        t0 = time.time()
        b.link()
        self.p.log("link: %s (%d bytes), stripped %d bytes" % (elf, os.path.getsize(elf), os.path.getsize(strip)))
        self._save("link", fp, [elf, strip], t0)
        return elf, strip

    def _prx(self):
        o = self.o
        if o.prx == "skip":
            self._step_begin("prx")
            self.p.warn("kernel helper module skipped (--prx skip): no crash handler / hardware counters on the PSP")
            self._step_end("prx", time.time(), False)
            return None
        if o.prx not in ("build", None):
            self._step_begin("prx")
            self._step_end("prx", time.time(), False)
            return o.prx
        b = self.builder
        from .build import prx_dir
        fp = fingerprint("prx", tree_hash(prx_dir(self.repo)), self.tc.kind, self.tc.version, self.tc.description)
        out = os.path.join(b.bdir, "prx", "ps2rc_exc.prx")
        if self._cached("prx", fp):
            return out
        t0 = time.time()
        try:
            b.build_prx()
        except ConvertError as e:
            self.p.warn("kernel helper module not built (%s): the game runs without the crash handler" % e.message)
            self._step_end("prx", t0, False)
            return None
        self._save("prx", fp, [out], t0)
        return out

    def _eboot(self, strip):
        o = self.o
        from .audience import verify_runtime_audience, verify_pbp_audience
        # Check before cached packaging, too: the actual runtime must carry its guard.
        verify_runtime_audience(open(strip, "rb").read(), o.audience)
        if o.output_format == "iso":
            from .psp_iso import validate_prx
            try:
                validate_prx(open(strip, "rb").read())
            except ValueError as e:
                raise ConvertError("eboot", str(e), "ISO requires the user PRX link mode") from e
        from ps2rc.pbp import Pbp, make_sfo, apply, check, blocking, PbpError
        title = o.title or self._profile()[1].get("title") or self.pack.get("id.psp_title") or self.folder
        digits = "".join(ch for ch in (self.ident.serial or "") if ch.isdigit())[:5]
        disc_id = o.disc_id or ("PSRC" + digits.rjust(5, "0"))       # never pspsdk's default (a real product id)
        if o.disc_id == "pspsdk":
            disc_id = None                                  # pspsdk's default id (byte-identical to build.mak)
        assets = {k: getattr(o, k) for k in ("icon0", "icon1", "pic0", "pic1", "snd0")}
        keep = self._old_assets() if o.update else {}
        if keep.get("title") and not o.title:
            title = keep["title"]
        fp = fingerprint("eboot", o.output_format, "bundle-icon-v1" if self._bundle_enabled() else None,
                         sha_file(strip), title, disc_id, o.fit, sorted((k, sha_file(v) if isinstance(v, str)
                                                                                  else None) for k, v in
                                                                                 keep.get("files", {}).items()),
                         {k: (sha_file(v) if v and os.path.isfile(v) else v) for k, v in assets.items()})
        out = os.path.join(self.work, "EBOOT.PBP")
        if self._cached("eboot", fp):
            verify_pbp_audience(out, o.audience)
            self._check_bundle_icon(Pbp.read(out))
            return out
        t0 = time.time()
        p = Pbp()
        p["PARAM.SFO"] = make_sfo(title, extra=[("MEMSIZE", self.builder.memsize)], disc_id=disc_id).build()
        p["DATA.PSP"] = open(strip, "rb").read()
        for slot, path in keep.get("files", {}).items():   # update: the folder's own menu assets, unless new ones
            p[slot] = open(path, "rb").read()
        icon1 = assets["icon1"]
        try:
            if icon1 and os.path.splitext(icon1)[1].lower() not in (".pmf",):
                # a clip / GIF: the window's path (ps2rc.xmb.clip: 3 s from the start, the centred cover crop,
                # PSMF 0012 with an entry-point map), the budget = what the music leaves
                from ps2rc.pbp.spec import MEDIA_BUDGET
                from ps2rc.xmb import clip
                snd = open(assets["snd0"], "rb").read() if assets["snd0"] else p["SND0.AT3"]
                icon1, rep = clip.make_icon1(icon1, budget=MEDIA_BUDGET - len(snd or b""), ffmpeg=self.ffmpeg)
                self.p.log("eboot: ICON1 from %s: %s" % (assets["icon1"], ", ".join(
                    "%s %s" % kv for kv in sorted(rep.items()) if kv[0] in ("frames", "bytes", "kbps", "seconds"))))
            notes = apply(p, icon0=assets["icon0"], icon1_src=icon1, pic0=assets["pic0"], pic1=assets["pic1"],
                          snd0=assets["snd0"], fit=o.fit, ffmpeg=self.ffmpeg, log=self.p.log, icon1_epmap=True)
        except PbpError as e:
            raise ConvertError("assets", str(e), "pick another picture / file, or leave that asset out")
        for n in notes:
            self.p.log("eboot: " + n)
        if self._bundle_enabled() and not p["ICON0.PNG"]:
            from ps2rc.pbp import placeholder
            p["ICON0.PNG"] = placeholder.icon0("PS2RC")
        self._check_bundle_icon(p)
        issues = check(p)
        stop = blocking(issues)
        if stop:
            raise ConvertError("eboot", "; ".join(i.message for i in stop))
        p.write(out)
        verify_pbp_audience(out, o.audience)
        self.p.log("eboot: %s, title %r, DISC_ID %s, %d bytes" % (out, title, disc_id or "(pspsdk default)",
                                                                  os.path.getsize(out)))
        self._save("eboot", fp, [out], t0)
        return out

    def _old_assets(self):
        """Update: the menu assets and title of the folder's EBOOT.PBP (kept unless new ones are given)."""
        if getattr(self, "previous_iso", None):
            from . import artifacts
            try:
                old = artifacts.old_media(self.previous_iso, os.path.join(self.work, "assets_prev"))
            except (OSError, ValueError) as e:
                raise ConvertError("update", str(e), "cannot discard unreadable existing menu assets") from e
            given = {"ICON0.PNG": "icon0", "ICON1.PMF": "icon1", "PIC0.PNG": "pic0", "PIC1.PNG": "pic1", "SND0.AT3": "snd0"}
            old["files"] = {slot: path for slot, path in old["files"].items() if getattr(self.o, given[slot]) is None}
            return old
        path = os.path.join(self.folder_dir, "EBOOT.PBP")
        out = {"files": {}}
        try:
            from ps2rc.pbp import Pbp, Sfo
            old = Pbp.read(path)
        except Exception:
            return out
        d = os.path.join(self.work, "assets_prev")
        os.makedirs(d, exist_ok=True)
        given = {"ICON0.PNG": "icon0", "ICON1.PMF": "icon1", "PIC0.PNG": "pic0", "PIC1.PNG": "pic1",
                 "SND0.AT3": "snd0"}
        for slot, opt in given.items():
            if old[slot] and getattr(self.o, opt) is None:
                fn = os.path.join(d, slot)
                with open(fn, "wb") as f:
                    f.write(old[slot])
                out["files"][slot] = fn
        try:
            out["title"] = Sfo.parse(old["PARAM.SFO"]).get("TITLE")
        except Exception:
            pass
        return out

    def _cfg_files(self, movies_on):
        """{file name: (text, kind)} of the run options files. A pack with [cfg] templates: the player's settings
        file (kind user; the converter's decisions and the given settings on the template's own lines) + the
        developer file <cfg>_dev<.ext>; otherwise one file of [stage.cfg] keys (the older form)."""
        o = self.o
        cfg_name = self.pack.get("runtime.cfg") or "ps2rc.cfg"
        players, dev, default = cfgfile.pack_templates(self.pack)
        if not players:
            text = "# run options (written by the PS2RC converter)\n" + "".join(
                "%s=%s\n" % kv for kv in self._cfg(movies_on).items())
            return {cfg_name: (text, "generated")}
        old = getattr(self, "old_manifest", None) or {}
        lang = o.lang or (old.get("cfg") or {}).get("lang") or default
        if lang not in players:
            raise ConvertError("options", "settings language %r: the pack has %s" % (lang, ", ".join(sorted(players))))
        tpl = cfgfile.read_text(players[lang])
        aliases = self.pack.get("cfg.aliases", {}) or {}
        model = self._audio_model()
        decisions = {aliases.get("movies", "movies"): "1" if movies_on else "0",
                     aliases.get("audio", "audio"): "1" if o.audio in ("all", "min") and model else "0"}
        tvals = cfgfile.parse(tpl)
        decided = {k: v for k, v in decisions.items()            # on its own line when the template differs; not in
                   if (k.lower() in tvals and tvals[k.lower()] != v) or (k.lower() not in tvals and v == "0")}
        #                                                          the template: only "off" (the runtime's default is on)
        settings = dict(decided)
        settings.update({str(k): str(v) for k, v in o.settings.items()})
        extra = [kv.split("=", 1) for kv in o.cfg]
        text = cfgfile.render_player(tpl, settings, [(k.strip(), v.strip()) for k, v in extra])
        self.cfg_info = {"name": cfg_name, "lang": lang, "template_keys": cfgfile.keys(tpl),
                         "decisions": decided, "dev": cfgfile.dev_name(cfg_name) if dev and o.dev_cfg else None}
        files = {cfg_name: (text, "user")}
        if dev and o.dev_cfg:
            files[cfgfile.dev_name(cfg_name)] = (cfgfile.read_text(dev), "generated")
        return files

    def _audio_model(self):
        from .build import hle_sources
        return "-DHLE_HAVE_AUDIO_MODEL" in hle_sources(self.repo, self._build_options().audio_model, self.pack,
                                                       self._profile()[1])[1]

    def _player_cfg_merged(self, name, text, src=None):
        """Update: the player's existing settings file merged into the new one (his values kept). src: the file to
        take his values from when it is not `name` (the older name of a folder converted by an earlier version)."""
        path = os.path.join(self.folder_dir, src or name)
        old = getattr(self, "old_manifest", None) or {}
        if not (self.o.update and os.path.isfile(path)):
            return text
        prev = open(path, "rb").read().decode("utf-8", errors="replace")
        oc = old.get("cfg") or {}
        pv = cfgfile.parse(prev)
        forget = {k.lower() for k, v in (oc.get("decisions") or {}).items()
                  if pv.get(k.lower()) == v}              # the converter's old decisions are not the player's
        forget |= {k.lower() for k in list(self.o.settings) + list(self.cfg_info["decisions"])}   # this run's win
        merged, info = cfgfile.merge_player(prev, text, oc.get("template_keys"), forget=forget)
        self.p.info("update: %s%s - your values kept (%s), new settings %s, dropped %s" % (
            name, " (from %s)" % src if src else "", ", ".join(info["kept"]) or "none changed from the defaults",
            ", ".join(info["added"]) or "none", ", ".join(info["dropped"]) or "none"))
        return merged

    def _cfg(self, movies_on):
        cfg = dict((k, str(v)) for k, v in (self.recipe.get("stage.cfg", {}) or {}).items())
        cfg["movies"] = "1" if movies_on else "0"
        from .build import hle_sources
        model = "-DHLE_HAVE_AUDIO_MODEL" in hle_sources(self.repo, self._build_options().audio_model, self.pack,
                                                        self._profile()[1])[1]
        cfg["audio"] = "1" if self.o.audio in ("all", "min") and model else "0"
        for kv in self.o.cfg:
            k, v = kv.split("=", 1)
            cfg[k.strip()] = v.strip()
        return cfg

    def _movie_tool(self):
        for t in (("ps2rc", "movies", "convert_movies_open.py"), ("tools", "movies", "convert_movies_open.py")):
            path = os.path.join(self.repo, *t)
            if os.path.exists(path):
                return path
        return os.path.join(self.repo, "ps2rc", "movies", "convert_movies_open.py")

    def movies_possible(self):
        """(bool, reason): the open movie path needs ffmpeg, the open converter of the checkout and a runtime that
        plays video-only PMF + WAV."""
        tool = self._movie_tool()
        player = next((x for x in (os.path.join(self.repo, "hle", "psp", "hle_wavsrc.c"),
                                   os.path.join(self.repo, "src", "hle", "psp", "hle_wavsrc.c")) if os.path.exists(x)),
                      os.path.join(self.repo, "hle", "psp", "hle_wavsrc.c"))
        if not self.recipe.get("stage.movies"):
            return False, "the pack lists no movies"
        if not os.path.exists(tool):
            return False, "this converter has no open movie converter (ps2rc/movies/convert_movies_open.py)"
        if not os.path.exists(player):
            return False, "this runtime cannot play the open movie format yet"
        if not self.ffmpeg:
            return False, "ffmpeg not found (install ffmpeg with libx264, or give --ffmpeg PATH)"
        return True, ""

    def _stage(self, eboot, prx):
        o, st = self.o, self.stager
        ok, why = self.movies_possible()
        if o.movies == "convert" and not ok:
            raise ConvertError("movies", "movies cannot be converted: %s" % why,
                               "use --movies skip (the game starts without its intro movies)")
        self.movies_on = ok and o.movies != "skip"
        cfgs = self._cfg_files(self.movies_on)
        bundle_files = self._bundle_files(eboot)
        boot_name = self.pack.get("id.boot_elf") or os.path.basename(self.ident.boot)
        sel = st.selection(o.audio if o.audio != "none" else None, self.ident.boot)
        fp = fingerprint("stage", self.folder_dir, o.output_format, bundle_files,
                         [(f.iso, f.size) for f in sel], sha_file(eboot), sha_file(prx) if prx else None,
                         sorted((k, v[0]) for k, v in cfgs.items()), self.recipe.get("stage.replace"),
                         tree_hash(os.path.join(self.work, "iso_meta.bin")),
                         tree_hash(os.path.join(self.work, "discmap.txt")))
        # Step records otherwise know file size only. Bootstrap identity/icon are
        # small, so check their actual bytes before trusting a warm stage record.
        for name, expected in bundle_files.items():
            path = os.path.join(self.folder_dir, name)
            try:
                with open(path, "rb") as f:
                    intact = f.read(len(expected) + 1) == expected
            except OSError:
                intact = False
            if not intact:
                self.rec.forget("stage")
                break
        if self._cached("stage", fp):
            return
        t0 = time.time()
        os.makedirs(self.folder_dir, exist_ok=True)
        st.copy_file(eboot, "EBOOT.PBP")
        for name, data in bundle_files.items():
            st.write_bytes(name, data)
        st.copy_file(os.path.join(self.disc_dir, boot_name), boot_name)
        st.copy_file(os.path.join(self.work, "discmap.txt"), "discmap.txt")
        st.copy_file(os.path.join(self.work, "iso_meta.bin"), "iso_meta.bin")
        if prx:
            st.copy_file(prx, "ps2rc_exc.prx")
        moves = self._cfg_moves()                     # a folder of an earlier version: its files' older names
        moved_to = {new: old for old, new in moves}
        for name, (text, kind) in cfgs.items():
            if kind == "user":
                text = self._player_cfg_merged(name, text, moved_to.get(name))
            st.write_bytes(name, text.encode("utf-8"))
        self._cfg_migrate(moves)
        files, total, lines = st.stage_disc(o.audio if o.audio != "none" else None, self.ident.boot,
                                           prune=not self.preserve_legacy_sources)
        with open(os.path.join(self.folder_dir, "disc_files.txt"), "w", encoding="ascii", newline="\n") as f:
            f.write("# disc files staged under disc/ (path, size in bytes)\n")
            f.write("\n".join(lines) + "\n")
        self.p.log("stage: %d disc files, %.1f MB%s, cfg %s" % (
            len(files), total / 1e6, " (%d hard links to the disc folder)" % st.linked if st.linked else "",
            " + ".join(sorted(cfgs))))
        self._save("stage", fp, [self.folder_dir + os.sep + "EBOOT.PBP", os.path.join(self.folder_dir, "disc")] +
                   [os.path.join(self.folder_dir, name) for name in bundle_files], t0)

    def _cfg_migrate(self, moves):
        """The old-name files after their values went into the new names: the player's file is kept as <name>.old
        (his edits are never lost); the developer file is removed when the converter made it unchanged (the folder's
        manifest says so), else kept as .old too. Recorded in the manifest ("cfg_migrated")."""
        fd = self.folder_dir
        old = ((getattr(self, "old_manifest", None) or {}).get("files") or {})
        self.cfg_migrated = []
        for o, n in moves:
            path = os.path.join(fd, o)
            if not os.path.isfile(path):
                continue
            info = old.get(o) or {}
            entry = {"from": o, "to": n, "converter": VERSION}
            if info.get("kind") == "generated" and info.get("sha256") == mf.hash_file(path)[0]:
                os.remove(path)
                entry["removed"] = True
                self.p.info("update: %s replaced by %s (removed: the converter made it, unchanged)" % (o, n))
            else:
                entry["kept_as"] = cfgfile.keep_old(fd, o)
                self.p.info("update: %s replaced by %s; the old file is kept as %s" % (o, n, entry["kept_as"]))
            self.cfg_migrated.append(entry)

    def _movies(self):
        o = self.o
        self._step_begin("movies")
        t0 = time.time()
        mdir = os.path.join(self.folder_dir, "movies")
        if not getattr(self, "movies_on", False):
            ok, why = self.movies_possible()
            self.p.info("movies: skipped (%s); the game starts without its intro movies"
                        % ("--movies skip" if o.movies == "skip" else why))
            if os.path.isdir(mdir) and not self.preserve_legacy_sources:
                shutil.rmtree(mdir)
            self._step_end("movies", t0, False)
            return
        names = self.recipe.get("stage.movies", [])
        src = os.path.join(self.work, "movies_src")
        outd = os.path.join(self.work, "movies_out")
        os.makedirs(src, exist_ok=True)
        fp = fingerprint("movies", names, bool(self.recipe.get("stage.movies_m1v")), self.recipe.get("stage.movie_vkbps"),
                         self.recipe.get("stage.movie_check_warn"), self.ffmpeg, tree_hash(os.path.dirname(self._movie_tool())))
        if not self.rec.valid("movies", fp):
            stems = []
            for n in names:                             # "DISC/PATH.PSS" or "DISC/PATH.PSS=STEM" (same file names in
                path, _, stem = n.partition("=")        # several folders get their own stems)
                f = self.disc.find(path)
                if f is None:
                    raise ConvertError("movies", "movie %s of the pack is not on the disc" % path)
                stem = stem or os.path.splitext(os.path.basename(f.rel))[0]
                self.disc.copy_to(f, os.path.join(src, stem + os.path.splitext(f.rel)[1]))
                stems.append(stem)
            extra = ["--m1v"] if self.recipe.get("stage.movies_m1v") else []
            for stem_, kbps in sorted((self.recipe.get("stage.movie_vkbps") or {}).items()):   # per-movie bit rates
                extra += ["--vkbps-for", "%s=%d" % (stem_, int(kbps))]
            for stem_ in self.recipe.get("stage.movie_check_warn") or []:                     # known false alarms
                extra += ["--check-warn", stem_]
            run_logged(script_cmd(self._movie_tool(), "--src",
                                  src, "--out", outd, "--ffmpeg", self.ffmpeg, *extra, "--names", *stems), self.repo,
                       self.env, os.path.join(self.work, "logs", "movies.log"), self.p, "movies")
            self.rec.save("movies", fp, [outd], time.time() - t0)
        os.makedirs(mdir, exist_ok=True)
        for fn in sorted(os.listdir(outd)):
            if fn.lower().endswith((".pmf", ".wav", ".m1v")):
                self.stager.copy_file(os.path.join(outd, fn), os.path.join("movies", fn))
        self._step_end("movies", t0, False)

    def _kind_of(self, r):
        boot_name = self.pack.get("id.boot_elf") or os.path.basename(self.ident.boot)
        ci = getattr(self, "cfg_info", None) or {}
        if r == ci.get("name"):
            return "user", "template:%s" % ci.get("lang")
        if r.startswith("disc/") or r == boot_name:
            return "game_data", "disc"
        if r.startswith("movies/"):
            return "generated", "disc"
        return "generated", None

    def _manifest_info(self):
        import hashlib
        ov = {}
        for n in self.pack.get("overlays.files", []) or []:
            pth = os.path.join(self.disc_dir, n)
            if os.path.exists(pth):
                ov[n] = mf.hash_file(pth)[0]
        ci = dict(getattr(self, "cfg_info", None) or {})
        return {"converter": VERSION, "runtime": self._runtime_fp(),
                "bundle": getattr(self, "bundle_info", None),
                "pack": {"name": self.pack.name, "fingerprint": tree_hash(self.pack.dir)},
                "game": {"serial": self.ident.serial, "version": self.ident.version, "region": self.ident.region},
                "disc": {"boot": self.ident.boot, "boot_sha256": self.ident.elf_sha256, "overlays_sha256": ov,
                         "label": getattr(self.disc, "label", None)},
                "options": {"output_format": self.o.output_format, "audio": self.o.audio, "movies": bool(getattr(self, "movies_on", False)),
                            "profile": self._profile()[0], "audience": self.o.audience,
                            "guard_assets_sha256": self._build_options().to_dict().get("guard_assets_sha256"),
                            "title_sha256": hashlib.sha256((self.o.title or "").encode()).hexdigest()},
                "cfg": ci, "cfg_migrated": list((getattr(self, "old_manifest", None) or {}).get("cfg_migrated") or [])
                + list(getattr(self, "cfg_migrated", None) or []),
                "runtime_files": list(self.recipe.get("stage.runtime_files", []) or []) + list(cfgfile.KEPT_OLD)}

    def _verify(self):
        self._step_begin("verify")
        t0 = time.time()
        from ps2rc.pbp import Pbp, check, blocking
        fd = self.folder_dir
        p = Pbp.read(os.path.join(fd, "EBOOT.PBP"))
        stop = blocking(check(p))
        if stop:
            raise ConvertError("verify", "EBOOT.PBP: %s" % "; ".join(i.message for i in stop))
        rows = {}
        for ln in open(os.path.join(fd, "discmap.txt"), encoding="ascii"):
            lsn, size, iso, rel = ln.split()
            rows[rel] = int(size)
        bad, staged = [], 0
        for ln in open(os.path.join(fd, "disc_files.txt"), encoding="ascii"):
            if ln.startswith("#") or not ln.strip():
                continue
            staged += 1
            rel, size = ln.split()[:2]
            path = os.path.join(fd, "disc", rel.replace("/", os.sep))
            if not os.path.isfile(path) or os.path.getsize(path) != rows.get(rel, -1):
                bad.append(rel)
        if bad:
            raise ConvertError("verify", "%d staged disc files are missing or have the wrong size: %s"
                               % (len(bad), ", ".join(bad[:5])), "run the converter again (the copy is resumed)")
        size = 0
        for dp, _d, fs in os.walk(fd):
            for fn in fs:
                size += os.path.getsize(os.path.join(dp, fn))
        with open(os.path.join(fd, "README_PS2RC.txt"), "w", encoding="utf-8", newline="\n") as f:
            f.write(README.format(folder=self.folder, size="%.2f GB" % (size / 1e9), version=VERSION,
                                  pack=self.pack.name, game="%s %s (%s)" % (self.ident.serial, self.ident.version,
                                                                            self.ident.region)))
        if self.o.manifest or self.o.output_format == "iso":
            allowed = self._iso_asset_names()
            data = mf.build(fd, self._manifest_info(), self._kind_of, self.md5cache, self.p, include=allowed)
            if self.o.output_format == "iso":
                data["files"] = {k: v for k, v in data["files"].items() if k in allowed}
                import hashlib
                game = sorted((r, v["size"], v["sha256"]) for r, v in data["files"].items() if v["kind"] == "game_data")
                data["disc"]["data_sha256"] = hashlib.sha256(json.dumps(game).encode()).hexdigest()
                self.package_manifest = data
            mf.write(fd, data)
            mf.write_md5_list(fd, data)
            self.p.log("verify: %s + MANIFEST.md5 of %d files, %.2f GB" % (
                mf.MANIFEST, len(data["files"]), sum(v["size"] for v in data["files"].values()) / 1e9))
            if getattr(self.stager, "rewritten", 0):
                self.p.warn("%d file(s) read back wrong once and were written again" % self.stager.rewritten)
        self.result["folder_bytes"] = size
        if self.o.update:
            self.result["update"] = {"written": self.stager.written, "rewritten": self.stager.rewritten,
                                     "report": getattr(self, "update_report", None) and self.update_report.to_dict()}
        self.p.info("verify: EBOOT.PBP valid; %d disc files present with the right sizes; folder %.2f GB"
                    % (staged, size / 1e9))
        self._step_end("verify", t0, False)

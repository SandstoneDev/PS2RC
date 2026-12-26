"""Speed edits of single translated functions, made on the player's machine (prepare_gen.py --guest-opt FILE).

FILE is the pack's guest_opt.toml: which function (address), which run-option key turns the edit off, and where in the
function it applies (addresses, register / offset facts). It holds no game code: the code that runs is the translation
of the player's own copy, edited here. Every edit must match exactly as often as the file says, else the build stops
(another game version or another back-end) - nothing is guessed.

  [[early_out]]  the function only stores zeros and returns while the key is on (its output is not used on the PSP)
      fn, key, default, zero_words = [["gp", offset], ...]
  [[path_clone]] a second copy of the function with a block left out: the code between its first conditional jump to
      `skip_to` and that label. It runs when the byte `guard` = ["gp", offset] is not 0 - the state in which the
      original takes that jump. The compiler then keeps only the registers the short path uses.
      fn, key, default, skip_to, guard, inline = [functions copied into the clone's unit as static inline]
  [[vu0_thin]]   VCALLMS calls of `entry` whose results the function reads from `keep_vi` only: the calls run the thin
      variant of the generated micro program (ps2rc.vu.micro_gen `thin`), the function's end completes the last one
      fn, entry, calls (count), fresh = [VF registers the function loads before every call], keep_vi
  [[edit]]       fn, decl (lines at the start of the body), seq = [{first, last, ops, base, before, after}] (a run of
      DMAC register accesses -> hle_sprq_*), subs = [{find (regular expression), with, count}]
"""
import re
import tomllib

DEFN = r"^void (fn_%s(?:__guest)?(?:__zbody)?)\(R5900Ctx \*c\)$"
KEY = ("{ extern int hle_x_gen; int hle_x_opt(const char *name, int def); static int g_ = -1, o_; "
       "if (g_ != hle_x_gen) { g_ = hle_x_gen; o_ = hle_x_opt(\"%s\", %d) != 0; } %s }")
REG = {"gp": 28, "sp": 29}
SEQ_DECL = r"""    int hle_sprdma_on(void); void hle_sprq_sw(R5900Ctx *c, uint32_t a, uint32_t v, int first, int last);
    uint32_t hle_sprq_lw(R5900Ctx *c, uint32_t a); uint32_t hle_sprq_poll(R5900Ctx *c, uint32_t a);
#undef SQW
#undef SQR
#undef SQP
#define SQW(b, o, v, F, L) do { if (hle_sprdma_on()) hle_sprq_sw(c, (b) + (uint32_t)(o), (uint32_t)(v), (F), (L)); \
    else rmbx_sw(c, m_, (b), (o), (v)); } while (0)
#define SQR(b, o) (hle_sprdma_on() ? hle_sprq_lw(c, (b) + (uint32_t)(o)) : rmbx_lw(c, m_, (b), (o)))
#define SQP(b, o) (hle_sprdma_on() ? hle_sprq_poll(c, (b) + (uint32_t)(o)) : rmbx_lw(c, m_, (b), (o)))"""


class GuestOptError(Exception):
    pass


def _addr(v):
    return "%08x" % (int(v, 0) if isinstance(v, str) else v)


class GuestOpt:
    def __init__(self, path):
        with open(path, "rb") as f:
            cfg = tomllib.load(f)
        self.rules = {}                                   # address -> [(kind, rule)]
        self.need = set()                                 # functions whose text a clone wants
        for kind in ("early_out", "path_clone", "vu0_thin", "edit"):
            for r in cfg.pop(kind, []):
                self.rules.setdefault(_addr(r["fn"]), []).append((kind, r))
                self.need |= {_addr(a) for a in r.get("inline", [])}
        if cfg:
            raise GuestOptError("%s: unknown tables: %s" % (path, ", ".join(sorted(cfg))))
        self.texts, self.done = {}, []

    @staticmethod
    def _find(text, addr):
        """(name, start, end) of the definition in a unit, or None"""
        m = re.search(DEFN % addr, text, re.M)
        if not m:
            return None
        e = text.find("\n}\n", m.start())
        if e < 0:
            raise GuestOptError("fn_%s: no end of the function found" % addr)
        return m.group(1), m.start(), e + 3

    def scan(self, text):
        """first pass over the prepared units: the functions to be copied into a clone's unit"""
        for a in self.need - set(self.texts):
            f = self._find(text, a)
            if f:
                self.texts[a] = text[f[1]:f[2]]

    def apply(self, text):
        for a, rules in self.rules.items():
            f = self._find(text, a)
            if not f:
                continue
            name, s, e = f
            body = text[s:e]
            for kind, r in rules:
                body = getattr(self, "_" + kind)(a, name, body, r)
                self.done.append("%s:%s" % (kind, a))
            text = text[:s] + body + text[e:]
        return text

    def finish(self):
        want = ["%s:%s" % (k, a) for a, rs in self.rules.items() for k, _ in rs]
        if sorted(want) != sorted(self.done):
            raise GuestOptError("functions not found exactly once in the translation: %s"
                                % ", ".join(sorted(set(want) ^ set(self.done)) or sorted(self.done)))
        return len(want)

    @staticmethod
    def _head(body, lines):
        """lines at the start of the function's block"""
        i = body.index("\n{\n") + 3
        return body[:i] + lines.rstrip("\n") + "\n" + body[i:]

    def _early_out(self, a, name, body, r):
        st = " ".join("rt_sw(c, c->r[%d].w[0] + (uint32_t)(%d), 0);" % (REG[b], o) for b, o in r["zero_words"])
        return self._head(body, "    " + KEY % (r["key"], r.get("default", 1), "if (o_) { %s return; }" % st))

    def _path_clone(self, a, name, body, r):
        lab = "L_%s" % _addr(r["skip_to"])
        lines = body.split("\n")
        j = [i for i, ln in enumerate(lines) if "goto %s;" % lab in ln]
        t = [i for i, ln in enumerate(lines) if ln.startswith(lab + ":;")]
        first = next((i for i, ln in enumerate(lines) if "goto L_" in ln), -1)
        if len(j) != 1 or len(t) != 1 or first != j[0] or t[0] <= j[0] or "if (t_)" not in lines[j[0]]:
            raise GuestOptError("fn_%s: the first jump is not one conditional jump to %s" % (a, lab))
        fast = "\n".join(lines[:j[0] + 1] + lines[t[0]:])
        for x in r.get("inline", []):
            x = _addr(x)
            if x not in self.texts:
                raise GuestOptError("fn_%s: fn_%s (inline) is not in the translation" % (a, x))
            t2, n = self.texts[x], "fn_%s__in_%s" % (x, a)
            t2 = re.sub(DEFN % x, "static inline __attribute__((always_inline)) void %s(R5900Ctx *c)" % n, t2, count=1,
                        flags=re.M)
            fast, k = re.subn(r"\bfn_%s\(c\);" % x, n + "(c);", fast)
            if not k:
                raise GuestOptError("fn_%s: the short path does not call fn_%s" % (a, x))
            fast = t2 + fast
        fast = fast.replace("void %s(R5900Ctx *c)\n" % name, "static __attribute__((noinline)) void %s__path(R5900Ctx *c)\n" % name)
        full = body.replace("void %s(R5900Ctx *c)\n" % name, "static __attribute__((noinline)) void %s__full(R5900Ctx *c)\n" % name)
        b, off = r["guard"]
        return (full + fast + "void %s(R5900Ctx *c)\n{\n    " % name
                + KEY % (r["key"], r.get("default", 1), "if (o_ && (rt_lb(c, c->r[%d].w[0] + (uint32_t)(%d)) & 0xFF)) "
                         "{ %s__path(c); return; }" % (REG[b], off, name))
                + "\n    %s__full(c);\n}\n" % name)

    def _vu0_thin(self, a, name, body, r):
        entry, fresh = r["entry"], r["fresh"]
        call = re.compile(r"rt_vu0_callms\(c, (0x[0-9a-f]+u), 0x%xu\);" % entry)
        cfc = {int(x) for x in re.findall(r"vu0_cfc2\(c, (\d+)\)", body)}
        if not cfc <= set(r["keep_vi"]):
            raise GuestOptError("fn_%s: reads VU0 control registers %s" % (a, sorted(cfc)))
        if len(re.findall(r"rt_vu0_callms\(", body)) != r["calls"] or len(call.findall(body)) != r["calls"]:
            raise GuestOptError("fn_%s: not %d calls of VU0 0x%x" % (a, r["calls"], entry))
        lines = body.split("\n")
        for i, ln in enumerate(lines):
            if call.search(ln):                           # every fresh register is loaded right before the call
                k = i
                while k > 0 and not lines[k].startswith("L_") and i - k <= 4 * len(fresh):
                    k -= 1
                got = {(int(x), int(y)) for x, y in
                       re.findall(r"c->vu0\.vf\[(\d+)\]\.w\[(\d)\] = ", "\n".join(lines[k:i]))}
                got = {x for x, _ in got if all((x, y) in got for y in range(4))}
                if not set(fresh) <= got:
                    raise GuestOptError("fn_%s: VF %s not loaded before the call" % (a, sorted(set(fresh) - got)))
        body = call.sub(r"if (thin_) hle_vu0_thin(c, 0x%xu); else rt_vu0_callms(c, \1, 0x%xu);" % (entry, entry), body)
        if len(re.findall(r"\breturn;", body)) != 1:
            raise GuestOptError("fn_%s: not one return" % a)
        i = body.rindex("\n", 0, body.index("return;")) + 1
        body = body[:i] + "    if (thin_) hle_vu0_thin_end(c);\n" + body[i:]
        return self._head(body, "    int hle_vu0_thin_on(void); void hle_vu0_thin(R5900Ctx *c, uint32_t addr); "
                                "void hle_vu0_thin_end(R5900Ctx *c);\n    const int thin_ = hle_vu0_thin_on();")

    def _edit(self, a, name, body, r):
        for q in r.get("seq", []):
            i = body.find(", %d, " % q["first"])
            j = body.find(", %d, " % q["last"], i)
            if i < 0 or j < 0 or body.count(", %d, " % q["first"]) != 1:
                raise GuestOptError("fn_%s: register sequence %d .. %d not found" % (a, q["first"], q["last"]))
            i, j = body.rindex("\n", 0, i) + 1, body.index("\n", j) + 1
            blk, n = body[i:j], 0
            base = r"\(uint32_t\)\(\(uint64_t\)\(int64_t\)%s\)" % q["base"]

            def sw(m):
                off = int(m.group(2))
                return "SQW(%s, %d, %s, %d, %d);" % (m.group(1), off, m.group(3), off == q["first"], off == q["last"])
            blk, k = re.subn(r"rmbx_sw\(c, m_, (%s), (-\d+), (.*)\);" % base, sw, blk)
            n += k
            blk, k = re.subn(r"rmbx_lw\(c, m_, (%s), (-\d+)\)" % base, r"SQR(\1, \2)", blk)
            n += k
            if n != q["ops"] or "rmbx_" in blk:
                raise GuestOptError("fn_%s: %d register accesses in %d .. %d, expected %d" % (a, n, q["first"],
                                                                                           q["last"], q["ops"]))
            body = body[:i] + q.get("before", "") + blk + q.get("after", "") + body[j:]
        for q in r.get("subs", []):
            body, k = re.subn(q["find"], q["with"], body, flags=re.M)
            if k != q.get("count", 1):
                raise GuestOptError("fn_%s: %r found %d times, expected %d" % (a, q["find"], k, q.get("count", 1)))
        return self._head(body, SEQ_DECL + "\n" + r.get("decl", ""))

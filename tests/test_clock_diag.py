"""Clock diagnostics: raw units and failure labels must survive host execution.

Breaks caught: signed subtraction at wrap, a hidden 333/5516 conversion,
zero iterations entering the decrement loop, and unavailable counters as zero.
"""
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_raw_clock_contract(tmp_path):
    header = ROOT / "hle/psp/hle_clock_diag.h"
    assert header.is_file(), "raw clock diagnostic contract is not implemented"
    source = tmp_path / "raw_clock.c"
    source.write_text(r'''
#include <assert.h>
#include <string.h>
#include "hle_clock_diag.h"
static unsigned calls;
static unsigned loop(unsigned n) { calls++; return n; }
int main(void) {
    char out[512];
    ClockDiagDelta d;
    uint32_t a[20] = {0}, b[20] = {0};
    a[1]=0xfffffff0u; b[1]=0x20u;
    a[2]=100; b[2]=500; a[7]=5; b[7]=8;
    clock_diag_delta(&d, 0xfffffff0u, 0x20u, a, b, 1);
    assert(d.elapsed_us==48 && d.sys_cycles==48 && d.cpu_cycles==400 && d.sleep_cycles==3);
    clock_diag_format(out,sizeof out,"spin",500000u,&d);
    assert(strstr(out,"N=500000 elapsed_us=48"));
    assert(strstr(out,"d_cpu=400") && strstr(out,"excluded=1"));
    assert(!strstr(out,"MHz") && !strstr(out,"5516"));
    clock_diag_delta(&d,10,10,a,b,0);
    clock_diag_format(out,sizeof out,"empty",0,&d);
    assert(strstr(out,"elapsed_us=0") && strstr(out,"counters=unavailable"));
    assert(!strstr(out,"d_cpu="));
    assert(clock_diag_run(0,loop)==0 && calls==0);
    assert(clock_diag_run(7,loop)==7 && calls==1);
    return 0;
}
''', encoding="utf-8")
    # WSL is already the supported host compiler environment; no downloads.
    def wsl(p):
        s = str(p.resolve()).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:]
    result = subprocess.run(["wsl", "-d", "Debian", "--", "gcc", "-std=c99", "-Wall", "-Wextra", "-Werror",
                             "-I", wsl(header.parent), wsl(source), "-o", wsl(tmp_path / "raw_clock")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run(["wsl", "-d", "Debian", "--", wsl(tmp_path / "raw_clock")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_opt_in_diagnostic_has_no_calibration_or_clock_setter(tmp_path):
    """Run production section C with fake PSP boundaries, not fake clock logic.

    Catches: a setter during diagnostics, a loop in gameplay watch, missing
    gear output, and stopping the diagnostic watcher at sixty seconds.
    """
    aw = (ROOT / "hle/psp/hle_aw_psp.c").read_text(encoding="utf-8")
    assert "void hle_aw_clock_diag_probe(" in aw, "one-shot raw probe is not implemented"
    section = aw[aw.index("static int cp_base,"):]
    source = tmp_path / "clock_policy_host.c"
    source.write_text(r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "hle_clock_diag.h"
static unsigned now_us, setters, loops, counter_calls;
static int diag_on=1,counters_ok=1;
static int cp_emu,cp_vita,cp_ark=5,pc_done;
static const char *cp_env="test ARK";
static unsigned bench_sink;
static int ck_diag;
static unsigned sceKernelGetSystemTimeLow(void) { return now_us++; }
static int scePowerGetCpuClockFrequencyInt(void) { return 333; }
static int scePowerGetBusClockFrequencyInt(void) { return 166; }
static unsigned sceDisplayGetVcount(void) { return 123; }
static int scePowerSetClockFrequency(int a,int b,int c) { (void)a;(void)b;(void)c;setters++;return 0; }
static void sceKernelDelayThread(unsigned us) { now_us+=us; }
static unsigned bench_loop(unsigned n) { loops++;now_us+=n/100;return 0; }
static int mhz_of(unsigned n) { return n*333/73; }
static int hle_mem_hen_speed(void) { return 453; }
static int hle_aw_auto_active(void) { return 0; }
static void cp_env_read(void) {}
static int cp_cfw_clock(void) { return 0; }
static int cw_sctrlHENGetVersion(void) { return 1; }
static int cw_sctrlHENGetMinorVersion(void) { return 0; }
static int k_pll_read(unsigned a,unsigned b) { (void)a;(void)b;return 0; }
static int kcall2(void *fn, unsigned a, unsigned b, unsigned *r) {
    (void)fn;(void)a;(void)b;(void)r;return 0;
}
static int hle_psp_diag_hw_raw(uint32_t a[20]) { counter_calls++;memset(a,0,80);a[1]=now_us*333;a[2]=now_us*222;return counters_ok; }
static const char *hle_cfg_get(const char *key) {
    if (!strcmp(key,"diag_clock")) return diag_on ? "1" : "0";
    if (!strcmp(key,"clock_log")) return "0";
    if (!strcmp(key,"cpu_clock_base")) return "333";
    return NULL;
}
static char output[32768];
static void log_line(const char *s) { strncat(output,s,sizeof output-strlen(output)-1); }
''' + section + r'''
int main(int argc,char **argv) {
    int scenario=argc>1?atoi(argv[1]):0;
    diag_on=scenario!=1; cp_emu=scenario==2; counters_ok=scenario!=3;
    char line[700];
    hle_aw_clock_entry(0);
    hle_aw_clock_policy();
    if (!diag_on) { assert(setters==1 && loops==0); return 0; } /* clock_log=0 unchanged */
    assert(setters==0);
    assert(loops==0);
    hle_aw_clock_policy_report(log_line);
    assert(strstr(output,"diag_clock=1") && !strstr(output,"CPU loop ~"));
    assert(!strstr(output,"numerator 73 = 333"));
    hle_aw_clock_diag_probe(log_line);
    if (cp_emu) {
        assert(strstr(output,"probes=unavailable") && counter_calls==0 && loops==0);
        return 0;
    }
    assert(strstr(output,"N=0 elapsed_us=") && strstr(output,"N=500000 elapsed_us="));
    assert(strstr(output,"N=2000000 elapsed_us=") && strstr(output,"N=8000000 elapsed_us="));
    assert(strstr(output,"kind=busy") && strstr(output,"kind=idle"));
    assert(strstr(output,"phase=end") && !strstr(output,"MHz"));
    if (!counters_ok) assert(strstr(output,"counters=unavailable") && !strstr(output," d_cpu="));
    unsigned done_loops=loops;
    hle_aw_clock_diag_probe(log_line);
    assert(loops==done_loops); /* never run the long probe twice */
    now_us=120000000;
    assert(hle_aw_clock_watch(line,sizeof line)>0);
    assert(strstr(line,"clock diag snapshot") && strstr(line,"reported_cpu="));
    assert(loops==done_loops);
    return 0;
}
''', encoding="utf-8")
    def wsl(p):
        s = str(p.resolve()).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:]
    result = subprocess.run(["wsl", "-d", "Debian", "--", "gcc", "-std=c99", "-Wno-pointer-to-int-cast",
                             "-I", wsl(ROOT / "hle/psp"), wsl(source), "-o", wsl(tmp_path / "clock_policy")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    for scenario in range(4):
        result = subprocess.run(["wsl", "-d", "Debian", "--", wsl(tmp_path / "clock_policy"), str(scenario)],
                                capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr


def test_clock_only_profiler_init_preserves_normal_hw_mode(tmp_path):
    """Catches hardware-only diagnostics silently enabling all zone probes."""
    code = (ROOT / "hle/core/hle_prof.c").read_text(encoding="utf-8")
    start = code.index("void hle_pz_init(void)")
    end = code.index("    for (int z = 0;", start)
    prefix = code[start:end] + "}\n"
    source = tmp_path / "clock_prof_init.c"
    source.write_text(r'''
#include <assert.h>
#include <stdarg.h>
#include <string.h>
static int hle_pz_opt_on,hle_pz_opt_hw,diag;
static const char *hle_cfg_get(const char *s) { (void)s;return diag?"1":"0"; }
static void hle_logf(const char *s,...) { (void)s; }
''' + prefix + r'''
int main(void) {
    diag=1;hle_pz_opt_on=0;hle_pz_opt_hw=1;hle_pz_init();
    assert(hle_pz_opt_on==0 && hle_pz_opt_hw==1);
    diag=1;hle_pz_opt_on=1;hle_pz_opt_hw=1;hle_pz_init();assert(hle_pz_opt_on==1);
    diag=0;hle_pz_opt_on=0;hle_pz_opt_hw=1;hle_pz_init();assert(hle_pz_opt_on==1);
    diag=0;hle_pz_opt_on=0;hle_pz_opt_hw=0;hle_pz_init();assert(hle_pz_opt_on==0);
}
''', encoding="utf-8")
    def wsl(p):
        s = str(p.resolve()).replace("\\", "/")
        return "/mnt/" + s[0].lower() + s[2:]
    result = subprocess.run(["wsl", "-d", "Debian", "--", "gcc", "-std=c99", wsl(source),
                             "-o", wsl(tmp_path / "prof_init")], capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    result = subprocess.run(["wsl", "-d", "Debian", "--", wsl(tmp_path / "prof_init")],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr

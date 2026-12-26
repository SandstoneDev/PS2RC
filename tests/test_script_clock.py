"""Regression: late virtual boot must not consume an opted-in gameplay input route.
Actual PSP pad and shared chain clock compile against host platform shims.
Host CLI --pad remains virtual and does not consume script_clock.
"""
import os
import subprocess
from pathlib import Path
import pytest
from ps2rc import config

ROOT = Path(__file__).resolve().parents[1]
PSP = ROOT / 'hle/psp'


def run_c(tmp_path, source, extra=(), args=()):
    (tmp_path/'case.c').write_text(source, newline='\n')
    command = (f'gcc -std=c99 -O2 -Wall -Wextra -Werror -I{config.posix_path(str(tmp_path))} '
               f'-I{config.posix_path(str(PSP))} {config.posix_path(str(tmp_path/"case.c"))} '
               + ' '.join(config.posix_path(str(x)) for x in extra)
               + f' -o {config.posix_path(str(tmp_path/"case"))} && '
               + config.posix_path(str(tmp_path/'case')) + ' ' + ' '.join(args))
    result = subprocess.run(config.bash_c_argv(command), capture_output=True, env=os.environ)
    assert result.returncode == 0, (result.stdout+result.stderr).decode(errors='replace')


@pytest.mark.wsl
def test_shared_active_clock_without_chain_and_backwards_time(tmp_path):
    # Losing standalone accumulation or rebasing on rollback breaks these literal totals.
    run_c(tmp_path, r'''
#include <assert.h>
#include "hle_chain.h"
int main(void) {
 HleChain c; hle_chain_init(&c);
 hle_chain_tick(&c, 90000000, 0); /* long loading boot */
 hle_chain_tick(&c, 100000000, 1); assert(c.active_us==0);
 hle_chain_tick(&c, 105000000, 1); assert(c.active_us==5000000);
 hle_chain_tick(&c, 104000000, 1); assert(c.active_us==5000000);
 hle_chain_tick(&c, 105000000, 1); assert(c.active_us==5000000);
 hle_chain_tick(&c, 106000000, 1); assert(c.active_us==6000000);
 /* Already corrected wall time excludes a 10s menu/movie: no clock increase. */
 hle_chain_tick(&c, 106000000, 1); assert(c.active_us==6000000);
 hle_chain_tick(&c, 111000000, 1); assert(c.active_us==11000000);
 assert(!c.due); /* no chain configured */
 hle_chain_init(&c); c.seen=1;c.seconds=120;c.warmup=5;
 hle_chain_tick(&c,100000000,0); hle_chain_tick(&c,200000000,1);
 assert(!hle_chain_tick(&c,324999999,1)); assert(c.active_us==124999999);
 assert(hle_chain_tick(&c,325000000,1)); assert(c.active_us==125000000);
 return 0;
}
''', [PSP/'hle_chain.c'])


@pytest.mark.wsl
@pytest.mark.parametrize('mode', ['gameplay', 'virtual', 'overshoot', 'overlap'])
def test_actual_psp_pad_late_boot_and_event_boundaries(tmp_path, mode):
    (tmp_path/'pspiofilemgr.h').write_text('')
    (tmp_path/'hle_cfg.h').write_text('const char *hle_cfg_get(const char *);\n')
    (tmp_path/'hle.h').write_text(r'''
#include <stdint.h>
#define EE_HZ 294912000u
extern uint64_t hle_vtime, hle_frame, hle_mainloop_iters;
void test_log(const char *,...);
#define LOG test_log
static inline unsigned gb(unsigned x) { (void)x; return 0; }
static inline void sb_(unsigned x,unsigned y) { (void)x;(void)y; }
''')
    (tmp_path/'pspctrl.h').write_text(r'''
#include <stdint.h>
#define PSP_CTRL_SELECT 1
#define PSP_CTRL_START 8
#define PSP_CTRL_UP 16
#define PSP_CTRL_RIGHT 32
#define PSP_CTRL_DOWN 64
#define PSP_CTRL_LEFT 128
#define PSP_CTRL_LTRIGGER 256
#define PSP_CTRL_RTRIGGER 512
#define PSP_CTRL_TRIANGLE 4096
#define PSP_CTRL_CIRCLE 8192
#define PSP_CTRL_CROSS 16384
#define PSP_CTRL_SQUARE 32768
#define PSP_CTRL_HOME 65536
#define PSP_CTRL_MODE_ANALOG 1
typedef struct { unsigned Buttons; uint8_t Lx,Ly; } SceCtrlData;
int sceCtrlSetSamplingCycle(int);
int sceCtrlSetSamplingMode(int);
int sceCtrlPeekBufferPositive(SceCtrlData *,int);
''')
    code = r'''
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <stdarg.h>
#include <stdint.h>
uint64_t hle_vtime,hle_frame,hle_mainloop_iters;
static double selected_time;
static const char *mode;
static char messages[16384];
void test_log(const char *fmt,...) { va_list ap;va_start(ap,fmt);vsnprintf(messages+strlen(messages),sizeof messages-strlen(messages),fmt,ap);va_end(ap); }
const char *hle_cfg_get(const char *key) {
 if(!strcmp(key,"script_clock")) return !strcmp(mode,"virtual")?NULL:"gameplay";
 if(!strcmp(key,"pad_script")) return !strcmp(mode,"overlap")?"5-11:0@80,00,6-7:0@ff,80":!strcmp(mode,"virtual")?"85-91:0@80,00":"5-11:0@80,00";
 return NULL;
}
double hle_plat_script_seconds(void) { return selected_time; }
const char *hle_plat_script_clock(void) { return !strcmp(mode,"virtual")?"virtual":"gameplay"; }
'''
    code += '#include "'+config.posix_path(str(PSP/'hle_pad.c'))+'"\n'
    code += r'''
int sceCtrlSetSamplingCycle(int n) { return n; }
int sceCtrlSetSamplingMode(int n) { return n; }
int sceCtrlPeekBufferPositive(SceCtrlData *p,int n) { p->Buttons=0;p->Lx=128;p->Ly=128;return n; }
static void sample(double t,int x,int y) {
 uint8_t sticks[4]={128,128,128,128}; selected_time=t;hle_frame++;
 /* Hardware's first gameplay starts after the old 85-91s virtual input expired. */
 hle_vtime=(uint64_t)(!strcmp(mode,"virtual")?0:95.0*EE_HZ)+(uint64_t)(t>0?t*EE_HZ:0);
 assert(hle_plat_pad_read(sticks)==0);
 if(sticks[2]!=x || sticks[3]!=y) { fprintf(stderr,"selected %.6f: actual %02x,%02x expected %02x,%02x\n",t,sticks[2],sticks[3],x,y); assert(0); }
}
int main(int argc,char **argv) {
 assert(argc==2);mode=argv[1];
 if(!strcmp(mode,"virtual")) {
  sample(84.999999,128,128);sample(85,128,0);sample(90.999999,128,0);
  sample(91,128,128);sample(95,128,128);return 0;
 }
 sample(-1,128,128);sample(0,128,128);
 if(!strcmp(mode,"overshoot")) { sample(12,128,128);assert(strstr(messages,"missed"));return 0; }
 sample(4.999999,128,128);sample(5,128,0);
 if(!strcmp(mode,"overlap")) { sample(6,255,128);sample(7,128,0); }
 sample(10.999999,128,0);sample(11,128,128);sample(12,128,128);
 assert(strstr(messages,"start") && strstr(messages,"end") && strstr(messages,"gameplay"));
 assert(strstr(messages,"80,00") && strstr(messages,"80,80"));
 return 0;
}
'''
    run_c(tmp_path, code, [PSP/'hle_padmap.c'], [mode])

@pytest.mark.wsl
@pytest.mark.parametrize('setting', ['gameplay', 'virtual', 'absent', 'invalid'])
def test_actual_platform_clock_and_menu_share_exclusions(tmp_path, setting):
    # Removing shared-clock selection or using pacing-adjusted time breaks this.
    platform = (PSP/'hle_psp.c').read_text()
    clock = platform.split('void hle_plat_pace_shift(uint64_t us)', 1)[1].split('/* (hle_bl.c)', 1)[0]
    menu = (PSP/'hle_menu_psp.c').read_text()
    menu = menu.split('static int m_init,', 1)[1].split('/* ------------------------------------------------------------------ HleMenuHost', 1)[0]
    driver = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "hle_chain.h"
#include "hle_script_clock.h"
#include "hle_menu_chord.h"
typedef long long SceInt64;
#define EE_HZ 294912000u
#define LOG(...) ((void)0)
static HleChain chain_run;
static uint64_t chain_excluded_us,hle_vtime,hle_mainloop_iters;
static SceInt64 pace_shift_us;
static int script_clock_mode=-1, polls;
volatile int hle_menu_req;
static uint64_t mock_now;
static const char *setting;
static SceInt64 sceKernelGetSystemTimeWide(void) { polls++;return mock_now; }
static const char *hle_cfg_get(const char *key) {
 if(!strcmp(key,"script_clock")) return !strcmp(setting,"absent")?NULL:setting;
 if(!strcmp(key,"menu_auto")) return "7";
 return NULL;
}
void hle_plat_pace_shift(uint64_t us)
'''+clock+'\nstatic int m_init,'+menu+r'''
static void advance(uint64_t now) { mock_now=now;hle_plat_active_us(); }
int main(int argc,char **argv) {
 (void)m_opens; /* the extracted menu filter does not include its UI-opening consumer */
 assert(argc==2);setting=argv[1];hle_chain_init(&chain_run);
 hle_vtime=95ull*EE_HZ;mock_now=100000000;
 const char *selected=hle_plat_script_clock();
 if(strcmp(setting,"gameplay")) {
  assert(!strcmp(selected,"virtual"));
  assert(hle_plat_script_seconds()==95.0);
  polls=0;for(int i=0;i<1000;i++) assert(!hle_plat_chain_due());assert(polls==0);
  hle_menu_pad_filter(0);assert(hle_menu_req); /* legacy overdue auto */
  return 0;
 }
 assert(!strcmp(selected,"gameplay"));
 assert(hle_plat_script_seconds()<0);hle_menu_pad_filter(0);assert(!hle_menu_req);
 advance(150000000); assert(chain_run.active_us==0); /* boot absent */
 hle_mainloop_iters=1;advance(200000000);assert(hle_plat_script_seconds()==0);
 advance(205000000);assert(hle_plat_script_seconds()==5);
 hle_menu_pad_filter(0);assert(!hle_menu_req);
 /* Menu/movie entry and return: API shifts excluded elapsed wall, not lag forgiveness. */
 mock_now=215000000;hle_plat_pace_shift(10000000);
 assert(hle_plat_script_seconds()==5);
 pace_shift_us+=99000000; /* pacing-only lag forgiveness must not change active time */
 assert(hle_plat_script_seconds()==5);
 advance(214000000);assert(hle_plat_script_seconds()==5); /* rollback clamped */
 advance(216000000);assert(hle_plat_script_seconds()==6);
 advance(216999999);hle_menu_pad_filter(0);assert(!hle_menu_req);
 advance(217000000);hle_menu_pad_filter(0);assert(hle_menu_req);
 hle_menu_req=0;advance(220000000);hle_menu_pad_filter(0);assert(!hle_menu_req); /* once */
 /* Same clock drives 5 warmup +120 active timeout, with pause excluded. */
 chain_run.seen=1;chain_run.seconds=120;chain_run.warmup=5;
 advance(334999999);assert(!chain_run.due && chain_run.active_us==124999999);
 advance(335000000);assert(chain_run.due && chain_run.active_us==125000000);
 return 0;
}
'''
    run_c(tmp_path, driver, [PSP/'hle_chain.c'], [setting])

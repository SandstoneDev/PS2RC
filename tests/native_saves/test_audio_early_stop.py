"""Run the real NTSC audio stop routine and init-state prefix against a strict SDK fake.

Early memory refusal occurs before audio init. It must not join UID0 or release
channel0; channel0 must still be released when it was actually acquired.
"""
from pathlib import Path
import os
import shlex
import subprocess

import pytest

from ps2rc import config

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / 'games/SLUS-20946_v3.00/engine/sound/psp/hle_audio_psp.c'
STUB = r'''
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef int SceUID;
typedef unsigned SceUInt;
enum { ZME_ON=1, ZME_SLEEP=2, ZME_STOPPED=3, ZMA_LIVE=1 };
static struct {
    int state_ready, mem_id, thid, ch, dump_fd, sim_th, boot_mem;
    int quit, running, me_state, me_mode, me_live_at_stop, boot_failed;
    uint64_t me_live_us, me_t0_us;
    void *mctl;
    void (*log)(void *, int, const char *, ...);
    struct { struct { void *ram; } e; } boot;
} A;
static int waits,deletes,releases,frees,unbinds,bad_uid,halts;
#define LOG(...) ((void)0)
static uint64_t now_us(void) { return 1000; }
static void sceKernelDelayThread(int n) { (void)n; }
static int sceKernelWaitThreadEnd(int id,SceUInt *t) {
    (void)t; waits++; if(id!=77){bad_uid++; return -1;} return 0;
}
static int sceKernelDeleteThread(int id) {deletes++;if(id!=77){bad_uid++;return -1;}return 0;}
static int sceAudioChRelease(int id) {releases++;if(id!=0){bad_uid++;return -1;}return 0;}
static int sceKernelFreePartitionMemory(int id) {frees++;if(id!=55){bad_uid++;return -1;}return 0;}
static int me_halt(int n) {(void)n;halts++;return 1;}
static void zma_jobs_unbind(void *p,int n) {(void)p;(void)n;unbinds++;}
'''
MAIN = r'''
static int fail(const char *s) {
    fprintf(stderr,"FAIL %s waits=%d deletes=%d releases=%d frees=%d bad_uid=%d\n",
        s,waits,deletes,releases,frees,bad_uid);return 1;
}
int main(int argc,char **argv) {
    if(argc!=2)return 2;
    if(!strcmp(argv[1],"before_init")) {
        if(hle_audio_psp_stop()!=1 || hle_audio_psp_stop()!=1 || waits || deletes || releases || frees || unbinds)
            return fail("stop before init must perform zero resource operations");
    } else {
        actual_init_state(NULL);
        if(!strcmp(argv[1],"init_off")) {
            if(hle_audio_psp_stop()!=1 || waits || releases || frees) return fail("init-off stop");
        } else if(!strcmp(argv[1],"partial_channel_zero")) {
            A.ch=0;A.boot_mem=55;A.boot.e.ram=(void*)1;
            if(hle_audio_psp_stop()!=1 || hle_audio_psp_stop()!=1 || releases!=1 || frees!=1 || waits || A.boot.e.ram)
                return fail("partial init must release acquired channel zero and boot block once");
        } else if(!strcmp(argv[1],"active")) {
            A.thid=77;A.ch=0;A.boot_mem=55;
            if(hle_audio_psp_stop()!=1 || hle_audio_psp_stop()!=1 || waits!=1 || deletes!=1 || releases!=1 || frees!=1)
                return fail("active stop and repeat");
        } else if(!strcmp(argv[1],"timeout")) {
            A.thid=77;A.ch=0;A.running=1;
            if(hle_audio_psp_stop()!=0 || waits || releases || deletes) return fail("running feeder timeout");
            A.running=0;
            if(hle_audio_psp_stop()!=0 || waits!=1 || deletes!=1 || releases!=1)
                return fail("first stop failure must remain sticky after later cleanup");
        } else if(!strcmp(argv[1],"me")) {
            A.me_state=ZME_ON;A.me_mode=ZMA_LIVE;
            if(hle_audio_psp_stop()!=1 || A.me_state!=ZME_STOPPED || halts!=1 || unbinds!=1 || waits || frees)
                return fail("initialised ME stop");
        } else if(!strcmp(argv[1],"boot_failed")) {
            A.boot_failed=1;if(hle_audio_psp_stop()!=0)return fail("boot failure");
            A.boot_failed=0;if(hle_audio_psp_stop()!=0)return fail("sticky boot failure");
        } else return 2;
    }
    if(bad_uid)return fail("invalid resource ID");
    puts("PASS audio stop");return 0;
}
'''


@pytest.fixture(scope='module')
def audio_stop_binary(tmp_path_factory):
    if not config.have_bash(): pytest.skip('requires bash/WSL and gcc')
    source = SOURCE.read_text(encoding='utf-8-sig')
    init = source[source.index('int hle_audio_psp_init('):]
    prefix = init[init.index('    memset(&A,'):init.index('    read_cfg();')]
    stop = source[source.index('int hle_audio_psp_stop(void)'):source.index('\nvoid hle_audio_psp_report(void)')]
    tmp = tmp_path_factory.mktemp('audio-early-stop')
    c, exe = tmp/'audio_stop.c', tmp/'audio_stop'
    c.write_text(STUB+'\nstatic void actual_init_state(void (*log)(void*,int,const char*,...)) {\n'+prefix+'}\n'+stop+MAIN,encoding='utf-8')
    command = 'gcc -std=c11 -O2 -Wall -Wextra -Werror %s -o %s' % tuple(shlex.quote(config.posix_path(str(p))) for p in (c,exe))
    args = ['wsl','--','bash','-lc',command] if os.name=='nt' else ['bash','-lc',command]
    result = subprocess.run(args,capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
    return config.posix_path(str(exe))


@pytest.mark.parametrize('case',['before_init','init_off','partial_channel_zero','active','timeout','me','boot_failed'])
def test_audio_stop_resource_lifecycle(audio_stop_binary,case):
    args = ['wsl','--',audio_stop_binary,case] if os.name=='nt' else [audio_stop_binary,case]
    result = subprocess.run(args,capture_output=True,text=True,timeout=15)
    assert result.returncode==0,result.stdout+result.stderr

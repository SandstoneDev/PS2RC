/* PSP I/O and the public CFW user API. No kernel addresses or firmware mutation. */
#include <pspkernel.h>
#include <pspiofilemgr.h>
#include <psploadexec.h>
#include <psploadexec_kernel.h> /* public PSPSDK VSH parameter layout; API itself is a user CFW export */
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include "hle_chain_psp.h"
int ps2rc_chain_loadexec_ms2(const char *, struct SceKernelLoadExecVSHParam *);
int hle_psp_is_emulator(void);

static unsigned word(const unsigned char *p)
{ return p[0] | (unsigned)p[1]<<8 | (unsigned)p[2]<<16 | (unsigned)p[3]<<24; }

static int read_cfg(HleChain *c, const char *dir, const char *name, int optional)
{
    char path[192];
    snprintf(path,sizeof path,"%s%s",dir,name);
    SceUID fd = sceIoOpen(path,PSP_O_RDONLY,0);
    if (fd < 0) return optional && (unsigned)fd == 0x80010002u ? 0 : -1;
    SceOff size = sceIoLseek(fd,0,PSP_SEEK_END);
    int rc = -1;
    if (size > 0 && size <= 128*1024 && sceIoLseek(fd,0,PSP_SEEK_SET) == 0) {
        char *data = malloc((unsigned)size);
        if (data) {
            if (sceIoRead(fd,data,(unsigned)size) == size) rc = hle_chain_parse(c,data,(unsigned)size);
            free(data);
        }
    }
    if (sceIoClose(fd) < 0) rc = -1;
    return rc;
}
static int target(const char *path, const char *label, unsigned index, unsigned count)
{
    if (!hle_chain_path(path)) return -1;
    SceUID fd = sceIoOpen(path,PSP_O_RDONLY,0);
    if (fd < 0) return fd;
    unsigned char h[40], magic[4];
    SceOff size = sceIoLseek(fd,0,PSP_SEEK_END);
    int rc = -1;
    if (size > 0 && sceIoLseek(fd,0,PSP_SEEK_SET) == 0 && sceIoRead(fd,h,sizeof h) == sizeof h &&
        hle_chain_pbp(h,sizeof h,(uint64_t)size) == 0) {
        unsigned off = word(h+8);
        if (sceIoLseek(fd,off,PSP_SEEK_SET) == off && sceIoRead(fd,magic,4) == 4 && !memcmp(magic,"\0PSF",4)) {
            off = word(h+32);
            if (sceIoLseek(fd,off,PSP_SEEK_SET) == off && sceIoRead(fd,magic,4) == 4 &&
                (!memcmp(magic,"\177ELF",4) || !memcmp(magic,"~PSP",4))) rc = 0;
        }
    }
    if (sceIoClose(fd) < 0) rc = -1;
    if (rc < 0) return rc;
    char dir[HLE_CHAIN_PATH];
    strcpy(dir,path); strrchr(dir,'/')[1] = 0;
    HleChain next; hle_chain_init(&next);
    /* Same precedence as hle_cfg load_dir: DEV first, then MAIN (MAIN wins). */
    if (read_cfg(&next,dir,"ps2rc_dev.cfg",1) < 0 || read_cfg(&next,dir,"ps2rc.cfg",0) < 0 ||
        hle_chain_validate(&next,path) < 0 || strcmp(next.label,label) || next.index != index || next.count != count)
        return -1;
    return 0;
}
static int launch(const char *path, const char *label, unsigned index, unsigned count)
{
    /* HOME can arrive while the target is being read after teardown. It cancels, never advances. */
    if (hle_chain_psp_cancelled()) { sceKernelExitGame(); return -2; }
    char args[HLE_CHAIN_PATH+HLE_CHAIN_TOKEN];
    unsigned path_n=strlen(path)+1;
    if (path_n >= HLE_CHAIN_PATH) return -1;
    memcpy(args,path,path_n);
    int n=snprintf(args+path_n,sizeof args-path_n,HLE_CHAIN_ARG "%s,%u,%u",label,index,count);
    if (n < 0 || (unsigned)n >= sizeof args-path_n) return -1;
    /* PPSSPP has no SystemCtrlForUser provider. Select its documented user API up front,
       never retry a failed ARK launch through a different API on physical PSP. */
    if (hle_psp_is_emulator()) {
        struct SceKernelLoadExecParam p;
        memset(&p,0,sizeof p);
        p.size = sizeof p; p.args = path_n+(unsigned)n+1; p.argp = args; p.key = "game";
        return sceKernelLoadExec(path,&p);
    }
#ifdef __mips__
    const volatile uint32_t *stub=(const volatile uint32_t *)(uintptr_t)ps2rc_chain_loadexec_ms2;
    if (!hle_chain_user_stub(stub[0],stub[1])) return -3;
#endif
    struct SceKernelLoadExecVSHParam p;
    memset(&p,0,sizeof p);
    p.size = sizeof p; p.args = path_n+(unsigned)n+1; p.argp = args; p.key = "game";
    return ps2rc_chain_loadexec_ms2(path,&p);
}
static void xmb(void) { sceKernelExitGame(); }
const HleChainOps hle_chain_psp_ops = {target,launch,xmb,hle_chain_psp_error};

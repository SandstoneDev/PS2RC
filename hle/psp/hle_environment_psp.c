/* The refusal screen exists only in builds of the optional physical-psp audience ([build] release_policy of a pack).
 * Hardware-safety probes remain protocol-only. Protocol: PPSSPP docs/emu-api. */
#ifdef HLE_PSP
#include "hle_environment.h"
#include <pspkernel.h>
#include <pspiofilemgr.h>
#include <psputility_sysparam.h>
#include <string.h>
static int env_query(const char *device, unsigned *out)
{
    return sceIoDevctl(device, 3, NULL, 0, out, sizeof *out);
}
int hle_psp_is_emulator(void)
{
    static int cached = -1;
    if (cached < 0) cached = hle_env_probe(env_query);
    return cached;
}
/* The nickname is editable, not trusted identity: an extra rule of the physical-psp audience.
 * Keep the hardware-safety emulator predicate protocol-only for ME/clock callers.
 */
int hle_environment_is_blocked(void)
{
#ifdef HLE_AUDIENCE_PHYSICAL_PSP
    static int cached = -1;
    if (cached < 0) {
        if (hle_psp_is_emulator()) cached = 1;
        else {
            char name[128];
            memset(name, 0xA5, sizeof name);
            int rc = sceUtilityGetSystemParamString(PSP_SYSTEMPARAM_ID_STRING_NICKNAME, name, sizeof name);
            cached = hle_env_nickname_blocked(rc, name, sizeof name);
        }
    }
    return cached;
#else
    return 0;   /* every other build starts anywhere */
#endif
}
#ifdef HLE_AUDIENCE_PHYSICAL_PSP
static const char env_policy_marker[] __attribute__((used)) = "PS2RC_PHYSICAL_PSP_GUARD_V1";
#include <pspdisplay.h>
#include <pspge.h>
#include <stdint.h>
#include <string.h>
#include <stdio.h>
#include "hle_environment_assets.h"
static const char env_asset_sha256[] __attribute__((used)) = HLE_GUARD_SOURCE_SHA256;
#define ENV_STRIDE 512
#define ENV_W 480
#define ENV_H 272
/* Separate HOME callback: no game, audio, clocks, chain or log teardown exists yet. */
static int env_exit(int a, int b, void *arg)
{
    (void)a; (void)b; (void)arg;
    sceKernelExitGame();
    return 0;
}
/* the only screen: one line in the middle of a black picture */
static void env_draw(volatile uint32_t *fb)
{
    int ox = (ENV_W - HLE_GUARD_WARNING_W) / 2, oy = (ENV_H - HLE_GUARD_WARNING_H) / 2;
    for (int y = 0; y < ENV_H; ++y)
        for (int x = 0; x < ENV_W; ++x) fb[y*ENV_STRIDE+x] = 0xFF000000u;
    for (int y = 0; y < HLE_GUARD_WARNING_H; ++y)
        for (int x = 0; x < HLE_GUARD_WARNING_W; ++x)
            if (hle_guard_warning[y*HLE_GUARD_WARNING_W+x]) fb[(oy+y)*ENV_STRIDE+ox+x] = 0xFFFFFFFFu;
}
#endif
void hle_environment_gate(const char *dir)
{
#ifdef HLE_AUDIENCE_PHYSICAL_PSP
    int blocked = hle_environment_is_blocked();
    if (!blocked) return;                       /* Unknown protocol/name queries pass. */
    char path[320];
    snprintf(path, sizeof path, "%splatform_check.log", dir ? dir : "");
    SceUID fd = sceIoOpen(path, PSP_O_WRONLY | PSP_O_CREAT | PSP_O_TRUNC, 0777);
    if (fd >= 0) {
        static const char reason[] = "PS2RC audience=physical-psp: protocol or owner-blocked nickname; terminal refusal; asset=" HLE_GUARD_SOURCE_SHA256 "\n";
        sceIoWrite(fd, reason, sizeof reason - 1);
        sceIoClose(fd);
    }
    int cb = sceKernelCreateCallback("ps2rc_env_exit", env_exit, NULL);
    if (cb < 0 || sceKernelRegisterExitCallback(cb) < 0) {
        sceKernelExitGame();                    /* never fall through to gameplay on setup failure */
        for (;;) sceKernelSleepThreadCB();
    }
    /* CPU writes to a buffer that is not displayed yet; no GE init. */
    volatile uint32_t *fb = (volatile uint32_t *)(((uintptr_t)sceGeEdramGetAddr() + 0x88000u) | 0x40000000u);
    sceDisplaySetMode(0, ENV_W, ENV_H);
    env_draw(fb);
    sceDisplaySetFrameBuf((void *)fb, ENV_STRIDE, PSP_DISPLAY_PIXEL_FORMAT_8888, PSP_DISPLAY_SETBUF_NEXTFRAME);
    for (;;) sceDisplayWaitVblankStartCB();     /* terminal; serves the HOME callback on this thread */
#else
    (void)dir;
#endif
}
#endif

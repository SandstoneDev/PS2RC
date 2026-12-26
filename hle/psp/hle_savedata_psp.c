/* Pre-game / post-teardown PSP utility transport; PS2 semantics and container selection live elsewhere. */
#include <pspkernel.h>
#include <pspgu.h>
#include <pspdisplay.h>
#include <psputility.h>
#include <stdio.h>
#include <string.h>
#include "hle_savedata_psp.h"

int hle_mem_vol_on(void) __attribute__((weak));
void hle_savedata_trace(const char *phase,int value) __attribute__((weak));
static void trace(const char *phase,int value) { if(hle_savedata_trace)hle_savedata_trace(phase,value); }

static SceUtilitySavedataParam parameter;
static unsigned int display_list[1024] __attribute__((aligned(64)));
static int owned;
/* Interoperability values: PSPSDK's utility header omits these. Before the first dialog GetStatus may return
   WRONG_TYPE (real PSP behavior represented by PPSSPP), rather than NONE. InitStart is the authority on busy. */
#define SDK_UTILITY_INVALID_STATUS ((int)0x80110001u)
#define SDK_UTILITY_WRONG_TYPE ((int)0x80110005u)

static int identifier(const char *s, unsigned capacity)
{
    if (!s || !s[0]) return 0;
    unsigned i;
    for (i=0; i<capacity && s[i]; i++) {
        unsigned char c=(unsigned char)s[i];
        if (!((c>='A' && c<='Z') || (c>='0' && c<='9') || c=='_' || c=='-')) return 0;
    }
    return i<capacity;
}

static int graphics_start(void)
{
    int e=sceGuInit();
    if (e<0) return e;
    e=sceGuStart(GU_DIRECT,display_list);
    if (e<0) { sceGuTerm();return e; }
    /* Two 512x272 8888 buffers occupy 1,114,112 of the PSP's 2 MiB eDRAM. No depth buffer/texture arena. */
    sceGuDrawBuffer(GU_PSM_8888,(void *)0,512);
    sceGuDispBuffer(480,272,(void *)(512u*272u*4u),512);
    sceGuOffset(2048-240,2048-136);
    sceGuViewport(2048,2048,480,272);
    sceGuScissor(0,0,480,272);
    sceGuEnable(GU_SCISSOR_TEST);
    sceGuClearColor(0xFF000000u);
    sceGuClear(GU_COLOR_BUFFER_BIT);
    e=sceGuFinish();
    if (e>=0) e=sceGuSync(0,0);
    if (e<0) { sceGuTerm();return e; }
    sceDisplayWaitVblankStart();
    sceGuDisplay(GU_TRUE);
    return 0;
}

static int clear_frame(void)
{
    int e=sceGuStart(GU_DIRECT,display_list);
    if (e<0) return e;
    sceGuClearColor(0xFF000000u);
    sceGuClear(GU_COLOR_BUFFER_BIT);
    e=sceGuFinish();
    return e<0 ? e : sceGuSync(0,0);
}

int hle_savedata_run(int save,const char *game_name,const char *slot,
                     const unsigned char key[16],const char *title,
                     void *data,unsigned capacity,unsigned *actual,
                     const void *icon,unsigned icon_bytes,int (*cancel)(void))
{
    trace("owned",owned);
    if (owned) return HLE_SAVEDATA_BUSY;
    int vol=hle_mem_vol_on && hle_mem_vol_on();
    trace("volatile",vol);
    if (vol) return HLE_SAVEDATA_BUSY;
    if (!identifier(game_name,sizeof parameter.gameName) || !identifier(slot,sizeof parameter.saveName) ||
        !key || !title || strlen(title)>=sizeof parameter.sfoParam.title || !data || !capacity || !actual ||
        (icon_bytes && !icon) || (save && *actual>capacity)) return HLE_SAVEDATA_BAD_ARGUMENT;
    owned=1;
    if (cancel && cancel()) { owned=0;return HLE_SAVEDATA_CANCELLED; }
    int preflight=sceUtilitySavedataGetStatus();
    trace("preflight",preflight);
    if (preflight!=PSP_UTILITY_DIALOG_NONE && preflight!=SDK_UTILITY_WRONG_TYPE) { owned=0;return HLE_SAVEDATA_BUSY; }

    memset(&parameter,0,sizeof parameter);
    parameter.base.size=sizeof parameter;
    parameter.base.language=PSP_SYSTEMPARAM_LANGUAGE_ENGLISH;
    parameter.base.buttonSwap=1;
    sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_LANGUAGE,&parameter.base.language);
    sceUtilityGetSystemParamInt(PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP,&parameter.base.buttonSwap);
    parameter.base.graphicsThread=17;
    parameter.base.accessThread=19;
    parameter.base.fontThread=18;
    parameter.base.soundThread=16;
    parameter.mode=save ? PSP_UTILITY_SAVEDATA_AUTOSAVE : PSP_UTILITY_SAVEDATA_AUTOLOAD;
    parameter.overwrite=save ? 1 : 0;
    strcpy(parameter.gameName,game_name);
    strcpy(parameter.saveName,slot);
    strcpy(parameter.fileName,"DATA.BIN");
    memcpy(parameter.key,key,sizeof parameter.key);
    strcpy(parameter.sfoParam.title,title);
    if (!strcmp(slot,"CARD1A") || !strcmp(slot,"CARD1B"))
        snprintf(parameter.sfoParam.savedataTitle,sizeof parameter.sfoParam.savedataTitle,"Saved games (%c)",slot[5]);
    else strcpy(parameter.sfoParam.savedataTitle,"Saved games");
    snprintf(parameter.sfoParam.detail,sizeof parameter.sfoParam.detail,"PS2RC memory card 1 (%s); %u bytes",
             slot,save ? *actual : capacity);
    parameter.sfoParam.parentalLevel=1;
    parameter.dataBuf=data;
    parameter.dataBufSize=capacity;
    parameter.dataSize=save ? *actual : 0;
    /* Media fields are output buffers during AUTOLOAD. Do not expose immutable packaged art for writes. */
    if (save && icon_bytes) {
        parameter.icon0FileData.buf=(void *)icon;
        parameter.icon0FileData.bufSize=icon_bytes;
        parameter.icon0FileData.size=icon_bytes;
    }

    int error=graphics_start();
    if (error<0) { owned=0;return error; }
    error=sceUtilitySavedataInitStart(&parameter);
    trace("init",error);
    if(error==SDK_UTILITY_INVALID_STATUS || error==SDK_UTILITY_WRONG_TYPE) {
        /* An explicit rejected start owns no SDK operation. In particular, do not update/shut down another
           dialog that won the global utility lock after our preflight. */
        trace("result",error);
        sceGuSync(0,0);sceGuTerm();owned=0;return error;
    }
    int shutdown_started=0,last_status=-999,traces=0;
    int saw_owned_state=0;
    for (;;) {
        int status=sceUtilitySavedataGetStatus();
        if(status!=last_status && traces<16) {trace("status",status);traces++;last_status=status;}
        if (status==PSP_UTILITY_DIALOG_NONE) break;
        if(error<0 && !saw_owned_state && status==SDK_UTILITY_WRONG_TYPE) break;
        if(status>=PSP_UTILITY_DIALOG_INIT && status<=PSP_UTILITY_DIALOG_FINISHED)saw_owned_state=1;
        /* HOME/cancel is observed but cannot release data while the SDK owns it. Caller exits after return. */
        if (cancel) (void)cancel();
        int frame=clear_frame();
        if (frame<0 && error>=0) error=frame;
        switch (status) {
        case PSP_UTILITY_DIALOG_INIT:
        case PSP_UTILITY_DIALOG_FINISHED:
            break;
        case PSP_UTILITY_DIALOG_VISIBLE:
            sceUtilitySavedataUpdate(1);
            break;
        case PSP_UTILITY_DIALOG_QUIT:
            if (!shutdown_started) {
                shutdown_started=1;
                int e=sceUtilitySavedataShutdownStart();
                if (e<0 && error>=0) error=e;
            }
            break;
        default:
            if (error>=0) error=status<0 ? status : HLE_SAVEDATA_BUSY;
            break;
        }
        sceDisplayWaitVblankStart();
        sceGuSwapBuffers();
    }
    /* NONE is the lifetime boundary, including failed shutdown/init paths. */
    if (error>=0) error=parameter.base.result;
    if (error>=0 && parameter.dataSize>capacity) error=HLE_SAVEDATA_BAD_LENGTH;
    if (error>=0) *actual=parameter.dataSize;
    trace("result",error);
    trace("size",(int)parameter.dataSize);
    sceGuSync(0,0);
    sceGuTerm();
    owned=0;
    return error<0 ? error : 0;
}

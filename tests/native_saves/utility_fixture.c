#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include "psputility.h"
#include "pspgu.h"
int hle_savedata_run(int,const char*,const char*,const unsigned char[16],const char*,void*,unsigned,unsigned*,const void*,unsigned,int(*)(void)) __attribute__((weak));
static SceUtilitySavedataParam *parameter;
static int active,state_index,updates,shutdowns,terms,initializations,vblanks,swaps,vol_on;
static int init_error,shutdown_error,result_error,oversize,gu_error,cancel_at,callback_calls,status_error;
static int preflight_wrong_type,init_reject;
static const char *mode;
static unsigned char bytes[128],icon[32],key[16];
static int states[]={1,1,2,2,3,3,4,0};
static unsigned traced;
void hle_savedata_trace(const char *phase,int value){(void)value;assert(phase&&*phase);traced++;}
#define CHECK(x,msg) do {if(!(x)){fprintf(stderr,"FAIL %s: %s\n",mode,msg);exit(1);}}while(0)
int hle_mem_vol_on(void){return vol_on;}
int sceUtilityGetSystemParamInt(int id,int *out){*out=id==8?9:1;return 0;}
static int cancel(void){callback_calls++;return cancel_at && callback_calls>=cancel_at;}
int sceUtilitySavedataGetStatus(void){
    if(!active)return preflight_wrong_type?(int)0x80110005u:0;
    CHECK(parameter && parameter->dataBuf==bytes && parameter->icon0FileData.buf==(parameter->mode?(void*)icon:NULL),"pinned SDK parameter/data/icon pointers");
    CHECK(state_index<8,"operation must drain, no infinite test loop");
    int state=states[state_index++];
    if(status_error && state_index==2)return -77;
    if(!state){parameter->base.result=result_error;parameter->dataSize=oversize?999:6;active=0;if(!parameter->mode)memcpy(bytes,"LOADED",6);}
    return state;
}
int sceUtilitySavedataInitStart(SceUtilitySavedataParam *p){
    initializations++;parameter=p;
    CHECK(p->base.size==sizeof *p,"SDK structure size");
    CHECK(p->base.language==9 && p->base.buttonSwap==1,"system language and swapped buttons");
    CHECK(p->base.graphicsThread==17&&p->base.accessThread==19&&p->base.fontThread==18&&p->base.soundThread==16,"priority values");
    CHECK(!strcmp(p->gameName,"P2RC1234ABCD")&&!strcmp(p->saveName,"CARD1A")&&!strcmp(p->fileName,"DATA.BIN"),"stable native IDs");
    CHECK(!strcmp(p->sfoParam.title,"Fixture game")&&!strcmp(p->sfoParam.savedataTitle,"Saved games (A)"),"XMB title and slot");
    CHECK(p->dataBuf==bytes&&p->dataBufSize==128&&p->dataSize==(p->mode?6:0),"actual bytes versus capacity");
    CHECK(p->mode ? p->icon0FileData.buf==icon&&p->icon0FileData.bufSize==32&&p->icon0FileData.size==32 : !p->icon0FileData.buf&&!p->icon0FileData.bufSize&&!p->icon0FileData.size,"SAVE pins full icon; LOAD cannot overwrite const art");
    CHECK(!memcmp(p->key,key,16),"matching stable key");
    if(init_reject)return (int)0x80110001u;
    if(init_error){if(init_error==2)active=1;return -31;}
    active=1;return 0;
}
void sceUtilitySavedataUpdate(int one){CHECK(one==1,"Update(1)");CHECK(active,"update while active");updates++;}
int sceUtilitySavedataShutdownStart(void){CHECK(active,"shutdown while active");shutdowns++;return shutdown_error?-44:0;}
int sceGuInit(void){return gu_error?-55:0;}
void sceGuTerm(void){CHECK(!active,"GU teardown only after utility NONE");terms++;}
int sceGuStart(int type,void *list){CHECK(type==0&&list&&((size_t)list&63)==0,"aligned dedicated display list");return 0;}
int sceGuFinish(void){return 0;}
int sceGuSync(int a,int b){(void)a;(void)b;return 0;}
void sceGuDrawBuffer(int p,void *b,int w){(void)b;CHECK(p==3&&w==512,"8888 framebuffer stride");}
void sceGuDispBuffer(int w,int h,void *b,int stride){(void)b;CHECK(w==480&&h==272&&stride==512,"display geometry");}
void sceGuOffset(unsigned x,unsigned y){(void)x;(void)y;}
void sceGuViewport(int x,int y,int w,int h){(void)x;(void)y;(void)w;(void)h;}
void sceGuScissor(int x,int y,int w,int h){(void)x;(void)y;(void)w;(void)h;}
void sceGuEnable(int a){(void)a;}
void sceGuClearColor(unsigned a){(void)a;}
void sceGuClear(int a){(void)a;}
int sceGuDisplay(int a){return a;}
void *sceGuSwapBuffers(void){swaps++;return NULL;}
int sceDisplayWaitVblankStart(void){vblanks++;return 0;}
int sceKernelDelayThread(unsigned u){(void)u;return 0;}
int main(int argc,char **argv){
    CHECK(argc==2,"mode");mode=argv[1];CHECK(hle_savedata_run!=NULL,"savedata adapter boundary absent");
    for(int i=0;i<16;i++)key[i]=(unsigned char)i;
    unsigned actual=6;int save=strcmp(mode,"load")!=0;
    if(!strcmp(mode,"init_error"))init_error=1;
    if(!strcmp(mode,"init_partial_error"))init_error=2;
    if(!strcmp(mode,"shutdown_error"))shutdown_error=1;
    if(!strcmp(mode,"result_error"))result_error=-66;
    if(!strcmp(mode,"oversize")){save=0;oversize=1;}
    if(!strcmp(mode,"cancel_pre"))cancel_at=1;
    if(!strcmp(mode,"cancel_active"))cancel_at=3;
    if(!strcmp(mode,"status_error"))status_error=1;
    if(!strcmp(mode,"volatile"))vol_on=1;
    if(!strcmp(mode,"gu_error"))gu_error=1;
    if(!strcmp(mode,"wrong_type_idle"))preflight_wrong_type=1;
    if(!strcmp(mode,"wrong_type_rejected")){preflight_wrong_type=1;init_reject=1;}
    int rc=hle_savedata_run(save,"P2RC1234ABCD","CARD1A",key,"Fixture game",bytes,sizeof bytes,&actual,icon,sizeof icon,cancel);
    if(!strcmp(mode,"save")||!strcmp(mode,"load")||!strcmp(mode,"cancel_active")||!strcmp(mode,"wrong_type_idle"))CHECK(rc==0,"successful lifecycle result");
    else CHECK(rc<0,"expected error result");
    if(!strcmp(mode,"load"))CHECK(actual==6&&!memcmp(bytes,"LOADED",6),"actual native LOAD bytes");
    if(!strcmp(mode,"oversize"))CHECK(actual==6,"failed load does not publish untrusted length");
    CHECK(!active,"return only after SDK idle");
    if(initializations&&!init_error&&!init_reject)CHECK(shutdowns==1 && updates==2-(status_error?0:0) && terms==1 && vblanks>=6 && swaps>=6,"full lifecycle with once-only shutdown");
    if(init_reject)CHECK(initializations==1&&shutdowns==0&&updates==0,"rejected init cannot pump/shutdown someone else's dialog");
    if(init_error==2)CHECK(shutdowns==1&&terms==1,"partial init must remain owned until NONE");
    if(vol_on||cancel_at==1||gu_error)CHECK(initializations==0,"refuse unsafe start");
    CHECK(traced,"bounded utility diagnostics hook");printf("PASS %s\n",mode);return 0;
}

#define main original_mc_fixture_main
#include "../memcard/mc_unit.c"
#undef main
#include <errno.h>
#include <fcntl.h>
#include <unistd.h>
#include <utime.h>
#include <time.h>
#include <sys/resource.h>
#include "pspiofilemgr.h"
#include "psputility.h"
#include "pspgu.h"
#include "hle_native_psp.h"
#include "hle_paths_psp.h"
#include "hle_card_store.h"

volatile int hle_exit_requested;
static HleBundle bundle;
static unsigned budget=10000000,allocated,peak;
static void *blocks[1024];static unsigned sizes[1024];
static unsigned block_count;
static int game_running,native_saves,native_loads,ignore_chstat=1;
static unsigned sdk_load_error;
static const char *cfg_mdir,*cfg_ddir;
static const char *locator_stat_error;
static int forbidden_reads;
static int expected_locator_stats;
static const char *expected_locator;
static int fat_rename;
static int borrowed_fds[64],borrowed_count,borrowed_released;
int hle_psp_disc_close_lru(void){if(!borrowed_count)return 0;CHECK(!close(borrowed_fds[--borrowed_count]),"release only owned dummy disc handle");borrowed_released++;return 1;}
static void descriptor_pressure(void){struct rlimit limit;CHECK(!getrlimit(RLIMIT_NOFILE,&limit),"get fd limit");limit.rlim_cur=32;CHECK(!setrlimit(RLIMIT_NOFILE,&limit),"set owned process fd limit");int fd;while((fd=open("/dev/null",O_RDONLY))>=0){CHECK(borrowed_count<64,"dummy fd capacity");borrowed_fds[borrowed_count++]=fd;}CHECK(errno==EMFILE&&borrowed_count>2,"reach real fd limit");CHECK(hle_psp_disc_close_lru()==1,"leave one slot for guest transaction");borrowed_released=0;}

int __real_rename(const char*,const char*);
int __wrap_rename(const char *a,const char *b){if(fat_rename&&access(b,F_OK)==0){errno=EEXIST;return -1;}return __real_rename(a,b);}
static SceUtilitySavedataParam *utility;
static int utility_active,utility_step;
static DIR *directories[128];static char dir_names[128][1024];
static int error_code(void){return (int)(0x80010000u|(unsigned)errno);}
static void mkdirs(const char *p){char q[1024];snprintf(q,sizeof q,"%s",p);for(char*s=q+1;*s;s++)if(*s=='/'){*s=0;mkdir(q,0700);*s='/';}mkdir(q,0700);}
SceUID sceKernelAllocPartitionMemory(int part,const char *name,int type,unsigned n,void *at){
    (void)part;(void)name;(void)type;(void)at;if(n>budget-allocated || block_count>=1023)return -1;
    unsigned id=++block_count;blocks[id]=calloc(1,n);if(!blocks[id])return -1;sizes[id]=n;allocated+=n;if(allocated>peak)peak=allocated;return id;
}
void *sceKernelGetBlockHeadAddr(SceUID id){return id>0&&id<=1023?blocks[id]:NULL;}
int sceKernelFreePartitionMemory(SceUID id){CHECK(id>0&&id<=1023&&blocks[id],"valid pinned partition free");allocated-=sizes[id];free(blocks[id]);blocks[id]=NULL;return 0;}
uint64_t sceKernelGetSystemTimeWide(void){const char *fixed=getenv("PS2RC_FIXTURE_FIXED_TIME");return fixed?strtoull(fixed,0,10):(uint64_t)getpid()*1000;}
int sceIoOpen(const char*p,int flags,int permissions){int fd=open(p,flags,permissions);return fd<0?error_code():fd;}
int sceIoRead(int fd,void *p,unsigned n){ssize_t r=read(fd,p,n);return r<0?error_code():(int)r;}
int sceIoWrite(int fd,const void*p,unsigned n){ssize_t r=write(fd,p,n);return r<0?error_code():(int)r;}
int sceIoClose(int fd){return close(fd)<0?error_code():0;}
int sceIoSync(const char*device,unsigned unknown){(void)unknown;return strcmp(device,"ms0:")?-1:0;}
static ScePspDateTime date(time_t stamp){struct tm d;gmtime_r(&stamp,&d);ScePspDateTime p={(unsigned short)(d.tm_year+1900),(unsigned short)(d.tm_mon+1),(unsigned short)d.tm_mday,(unsigned short)d.tm_hour,(unsigned short)d.tm_min,(unsigned short)d.tm_sec,0};return p;}
static void get_stat(const struct stat *s,SceIoStat *out){memset(out,0,sizeof *out);out->st_mode=s->st_mode;out->st_size=s->st_size;out->sce_st_ctime=date(s->st_mtime);out->sce_st_mtime=date(s->st_mtime);out->sce_st_atime=date(s->st_atime);}
int sceIoGetstat(const char*p,SceIoStat*out){
    if(expected_locator&&!strcmp(expected_locator,p))expected_locator_stats++;
    if(strstr(p,"OTHER_PRIVATE")||!strncmp(p,"disc0:",6))forbidden_reads++;
    if(locator_stat_error&&!strcmp(locator_stat_error,p))return (int)0x8001000du;
    struct stat s;if(stat(p,&s))return error_code();get_stat(&s,out);return 0;
}
int sceIoChstat(const char*p,SceIoStat*s,int flags){
    (void)flags;if(ignore_chstat)return 0;
    struct tm d={0};d.tm_year=s->sce_st_mtime.year-1900;d.tm_mon=s->sce_st_mtime.month-1;d.tm_mday=s->sce_st_mtime.day;d.tm_hour=s->sce_st_mtime.hour;d.tm_min=s->sce_st_mtime.minute;d.tm_sec=s->sce_st_mtime.second;
    struct utimbuf u={timegm(&d),timegm(&d)};return utime(p,&u)?error_code():0;
}
int sceIoMkdir(const char*p,int m){return mkdir(p,m)?error_code():0;}
int sceIoDopen(const char*p){for(int i=1;i<128;i++)if(!directories[i]){directories[i]=opendir(p);if(!directories[i])return error_code();snprintf(dir_names[i],1024,"%s",p);return i;}return -1;}
int sceIoDread(int fd,SceIoDirent*out){errno=0;struct dirent *e=readdir(directories[fd]);if(!e)return errno?error_code():0;snprintf(out->d_name,sizeof out->d_name,"%s",e->d_name);char p[1400];snprintf(p,sizeof p,"%s/%s",dir_names[fd],e->d_name);return sceIoGetstat(p,&out->d_stat)<0?-1:1;}
int sceIoDclose(int fd){int r=closedir(directories[fd]);directories[fd]=NULL;return r?error_code():0;}
const HleBundle *hle_paths_bundle(void){return &bundle;}
const char *hle_cfg_get(const char *key){if(!strcmp(key,"memcard_dir"))return cfg_mdir;if(!strcmp(key,"disc_dir"))return cfg_ddir;return NULL;}
const char *hle_paths_asset_root(void){return bundle.assets;}
int hle_paths_asset(const char *logical,char*out,size_t n){CHECK(!strcmp(logical,"SAVEICON.PNG"),"only own icon asset read");return snprintf(out,n,"fixture.png")>=(int)n?-1:0;}
int __wrap_hle_plat_mc_config(char *out,size_t n){const char *p=hle_native_card_root();if(!p)return 0;return snprintf(out,n,"%s",p)>=(int)n?0:1;}

static char save_path[1024];
int hle_mem_vol_on(void){return game_running;}
int sceUtilityGetSystemParamInt(int id,int*out){*out=id==8?1:1;return 0;}
int sceUtilitySavedataInitStart(SceUtilitySavedataParam *p){
    CHECK(!game_running,"SDK only before/after game and volatile lifetime");CHECK(hle_native_busy(),"controller busy flag spans SDK operation");utility=p;utility_active=1;utility_step=0;
    char dir[1024];snprintf(dir,sizeof dir,"ms0:/PSP/SAVEDATA/%s%s",p->gameName,p->saveName);mkdirs(dir);snprintf(save_path,sizeof save_path,"%s/DATA.BIN",dir);
    if(p->mode)native_saves++;else native_loads++;return 0;
}
int sceUtilitySavedataGetStatus(void){
    if(!utility_active)return 0;
    static const int states[]={1,2,3,4,0};int s=states[utility_step++];
    if(!s){
        FILE *f=fopen(save_path,utility->mode?"wb":"rb");utility->base.result=f?0:-1;
        if(f){if(utility->mode){CHECK(fwrite(utility->dataBuf,1,utility->dataSize,f)==utility->dataSize,"native write");}
        else{unsigned n=(unsigned)fread(utility->dataBuf,1,utility->dataBufSize,f);utility->dataSize=n;}CHECK(!fclose(f),"native close");}
        if(!utility->mode&&sdk_load_error&&!strcmp(utility->saveName,"CARD1A"))utility->base.result=(int)sdk_load_error;
        utility_active=0;
    }
    return s;
}
void sceUtilitySavedataUpdate(int x){CHECK(x==1,"Update1");}
int sceUtilitySavedataShutdownStart(void){return 0;}
int sceGuInit(void){CHECK(!game_running,"GU lifetime");return 0;}
void sceGuTerm(void){CHECK(!utility_active,"native context not freed while SDK owns it");}
int sceGuStart(int a,void*b){(void)a;(void)b;return 0;}
int sceGuFinish(void){return 0;}int sceGuSync(int a,int b){(void)a;(void)b;return 0;}
void sceGuDrawBuffer(int a,void*b,int c){(void)a;(void)b;(void)c;}void sceGuDispBuffer(int a,int b,void*c,int d){(void)a;(void)b;(void)c;(void)d;}
void sceGuOffset(unsigned a,unsigned b){(void)a;(void)b;}void sceGuViewport(int a,int b,int c,int d){(void)a;(void)b;(void)c;(void)d;}
void sceGuScissor(int a,int b,int c,int d){(void)a;(void)b;(void)c;(void)d;}void sceGuEnable(int a){(void)a;}
void sceGuClearColor(unsigned a){(void)a;}void sceGuClear(int a){(void)a;}int sceGuDisplay(int a){return a;}void *sceGuSwapBuffers(void){return NULL;}
int sceDisplayWaitVblankStart(void){return 0;}int sceKernelDelayThread(unsigned a){(void)a;return 0;}

static int saw_legacy;
static int saw_deep;
static int metadata(void*ctx,const HleMcEntryInfo*e){(void)ctx;if(!strcmp(e->path,"legacy")){saw_legacy=1;CHECK(e->mtime.year==2001&&e->ctime.year==2001,"legacy timestamps must survive ignored Chstat");}return 0;}
static int deep_metadata(void*ctx,const HleMcEntryInfo*e){(void)ctx;if(!e->is_dir){saw_deep=1;CHECK(strlen(e->path)==511&&e->size==3&&e->mtime.year==2001,"511-byte relative path and source date survive joined paths");}return 0;}
static void legacy_fixture_file(const char*p,const char *data_,time_t stamp){FILE*f=fopen(p,"wb");CHECK(f,"legacy fixture file");unsigned n=(unsigned)strlen(data_);CHECK(fwrite(data_,1,n,f)==n,"write fixture");fclose(f);struct utimbuf u={stamp,stamp};CHECK(utime(p,&u)==0,"fixture dates");}
/* Compare the entire selected source namespace, including directory entry names, file bytes and stable inode
   metadata. Access time is excluded because a read-only traversal may update it on the host filesystem. */
static uint32_t source_digest(const char *p,unsigned depth){
    CHECK(depth<32,"bounded source snapshot");struct stat st;CHECK(!lstat(p,&st),"snapshot source metadata");
    uint64_t values[]={(uint64_t)st.st_mode,(uint64_t)st.st_size,(uint64_t)st.st_mtim.tv_sec,(uint64_t)st.st_mtim.tv_nsec,
        (uint64_t)st.st_ctim.tv_sec,(uint64_t)st.st_ctim.tv_nsec,(uint64_t)st.st_ino,(uint64_t)st.st_nlink};
    uint32_t digest=hle_st_crc32(values,sizeof values);
    if(S_ISDIR(st.st_mode)){
        char names[128][256];unsigned count=0;DIR*d=opendir(p);CHECK(d,"snapshot source directory");struct dirent*e;
        while((e=readdir(d))){if(!strcmp(e->d_name,".")||!strcmp(e->d_name,".."))continue;CHECK(count<128,"snapshot entries");snprintf(names[count++],256,"%s",e->d_name);}
        CHECK(!closedir(d),"snapshot close");
        for(unsigned i=1;i<count;i++)for(unsigned j=i;j&&strcmp(names[j-1],names[j])>0;j--){char t[256];memcpy(t,names[j],256);memcpy(names[j],names[j-1],256);memcpy(names[j-1],t,256);}
        for(unsigned i=0;i<count;i++){char child[1400];CHECK(snprintf(child,sizeof child,"%s/%s",p,names[i])<(int)sizeof child,"snapshot path");uint32_t part=source_digest(child,depth+1);digest=(digest*16777619u)^hle_st_crc32(names[i],strlen(names[i]));digest=(digest*16777619u)^part;}
    }else{
        CHECK(S_ISREG(st.st_mode),"only owned ordinary source fixtures");FILE*f=fopen(p,"rb");CHECK(f,"snapshot file");unsigned char b[256];size_t n;
        while((n=fread(b,1,sizeof b,f)))digest=(digest*16777619u)^hle_st_crc32(b,n);CHECK(!ferror(f)&&!fclose(f),"snapshot file close");
    }
    return digest;
}
static void write_guest(const char *bytes_){
    int fd=mc_open("save",0x203);CHECK(fd>=0,"guest open");unsigned n=(unsigned)strlen(bytes_);memcpy(hle_ram+G_BUF,bytes_,n);CHECK(mc_write(fd,G_BUF,n)==(int)n,"guest write");CHECK(mc_close(fd)==0,"guest durable close/full checkpoint");
}
typedef struct{unsigned char *bytes;unsigned n;} TestMemory;
static int64_t test_read(void*ctx,uint32_t off,void*p,uint32_t n){TestMemory*m=ctx;if(off>m->n||n>m->n-off)return -1;memcpy(p,m->bytes+off,n);return n;}
static void put32(unsigned char*p,uint32_t n){for(int i=0;i<4;i++)p[i]=(unsigned char)(n>>(8*i));}
static void valid_conflict(void){
    const char*p="ms0:/PSP/SAVEDATA/P2RC1234ABCDCARD1A/DATA.BIN";unsigned char bytes[4096],tmp[512];
    FILE*f=fopen(p,"rb");CHECK(f,"native fixture source");unsigned n=(unsigned)fread(bytes,1,sizeof bytes,f);fclose(f);
    HleStEntry entries[8];HleStSummary summary;TestMemory mem={bytes,n};HleStIO io={&mem,test_read,NULL};
    CHECK(!hle_st_decode(&io,n,bundle.game_id,entries,8,&summary,tmp,sizeof tmp),"decode fixture before valid conflict mutation");
    CHECK(summary.count==2&&!entries[1].is_dir&&entries[1].size,"fixture file");HleStEntry*e=&entries[1];bytes[e->payload_offset]^=1;
    unsigned record=e->payload_offset-(unsigned)strlen(e->path)-48;
    put32(bytes+record+24,hle_st_crc32(bytes+e->payload_offset,e->size));put32(bytes+36,hle_st_crc32(bytes+48,n-48));put32(bytes+40,0);put32(bytes+40,hle_st_crc32(bytes,48));
    CHECK(!hle_st_decode(&io,n,bundle.game_id,entries,8,&summary,tmp,sizeof tmp),"conflicting native fixture remains fully valid");
    f=fopen(p,"wb");CHECK(f&&fwrite(bytes,1,n,f)==n,"write owned conflict fixture");fclose(f);
}
int main(int argc,char**argv){
    CHECK(argc==3,"owned case root required");mode=argv[1];CHECK(chdir(argv[2])==0,"owned cwd");hle_ram_end=16u<<20;hle_ram=calloc(1,hle_ram_end);
    memset(&bundle,0,sizeof bundle);bundle.enabled=1;strcpy(bundle.state,"ms0:/PSP/PS2RC/FIXTURE/");strcpy(bundle.game_id,"owned-fixture-v1");strcpy(bundle.game_name,"P2RC1234ABCD");strcpy(bundle.title,"Fixture game");strcpy(bundle.assets,"ms0:/PSP/GAME/PS2RC_CURRENT/");
    mkdirs("ms0:/PSP/PS2RC/FIXTURE");FILE *icon=fopen("fixture.png","wb");CHECK(icon,"icon");fwrite("12345678",1,8,icon);fclose(icon);
    char locator_source[1152]="";int locator_bad=0,locator_empty=0,check_source_namespace=0;uint32_t original_source_digest=0;char long_locator[1400];
    if(!strncmp(mode,"locator_",8)){
        strcpy(bundle.legacy,"ms0:/PSP/GAME/PS2RC_DESCRIPTOR/");
        if(!strcmp(mode,"locator_mdir_relative")){
            cfg_mdir="custom_card";cfg_ddir="ms0:/PSP/GAME/PS2RC_WRONG/data/";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_DESCRIPTOR/custom_card");
        }else if(!strcmp(mode,"locator_mdir_absolute")){
            cfg_mdir="ms0:/PSP/PS2RC/EXPLICIT/card";cfg_ddir="ms0:/PSP/GAME/OTHER_PRIVATE/data/";strcpy(locator_source,cfg_mdir);
        }else if(!strcmp(mode,"locator_ddir_shared")){
            cfg_ddir="ms0:/PSP/GAME/PS2RC_SHARED/data";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_SHARED/data/memcard/slot1");
        }else if(!strcmp(mode,"locator_ddir_relative")){
            cfg_ddir="data";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_DESCRIPTOR/data/memcard/slot1");
        }else if(!strcmp(mode,"locator_ddir_current")){
            bundle.legacy[0]=0;cfg_ddir="data";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_CURRENT/data/memcard/slot1");
        }else if(!strcmp(mode,"locator_ddir_iso_no_base")){
            bundle.iso=1;bundle.legacy[0]=0;strcpy(bundle.assets,"disc0:/PSP_GAME/USRDIR/");cfg_ddir="data";locator_bad=1;
        }else if(!strcmp(mode,"locator_renamed_eboot")){
            strcpy(bundle.assets,"ms0:/PSP/GAME/My Game/");strcpy(bundle.legacy,bundle.assets);cfg_mdir="memcard/slot1";strcpy(locator_source,"ms0:/PSP/GAME/My Game/memcard/slot1");
        }else if(!strcmp(mode,"locator_current_eboot")){
            bundle.legacy[0]=0;cfg_mdir="custom_card";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_CURRENT/custom_card");
        }else if(!strcmp(mode,"locator_iso_relative")){
            bundle.iso=1;strcpy(bundle.assets,"disc0:/PSP_GAME/USRDIR/");cfg_mdir="custom_card";strcpy(locator_source,"ms0:/PSP/GAME/PS2RC_DESCRIPTOR/custom_card");
        }else if(!strcmp(mode,"locator_iso_no_base")){
            bundle.iso=1;bundle.legacy[0]=0;strcpy(bundle.assets,"disc0:/PSP_GAME/USRDIR/");cfg_mdir="custom_card";locator_bad=1;
        }else if(!strcmp(mode,"locator_missing")){
            cfg_mdir="ms0:/PSP/PS2RC/EXPLICIT/absent";expected_locator=cfg_mdir;locator_empty=1;
        }else if(!strcmp(mode,"locator_no_hint")){
            bundle.legacy[0]=0;strcpy(bundle.assets,"ms0:/PSP/GAME/OWNER_PRODUCT/");locator_empty=1;
        }else if(!strcmp(mode,"locator_forbidden")){
            cfg_mdir="ms0:/PSP/GAME/OTHER_PRIVATE/memcard/slot1";strcpy(locator_source,cfg_mdir);locator_bad=1;
        }else if(!strcmp(mode,"locator_traversal")){
            cfg_mdir="../PS2RC_OTHER/card";locator_bad=1;
        }else if(!strcmp(mode,"locator_ddir_traversal")){
            cfg_ddir="../PS2RC_OTHER/data";locator_bad=1;
        }else if(!strcmp(mode,"locator_disc0")){
            cfg_mdir="disc0:/PSP_GAME/USRDIR/memcard/slot1";locator_bad=1;
        }else if(!strcmp(mode,"locator_truncated")){
            memset(long_locator,'x',sizeof long_locator-1);long_locator[sizeof long_locator-1]=0;
            memcpy(long_locator,"ms0:/PSP/PS2RC/",15);cfg_mdir=long_locator;locator_bad=1;
        }else if(!strcmp(mode,"locator_io")){
            cfg_mdir="ms0:/PSP/PS2RC/EXPLICIT/denied";strcpy(locator_source,cfg_mdir);locator_stat_error=cfg_mdir;locator_bad=1;
        }else if(!strcmp(mode,"locator_authoritative")){
            cfg_mdir="ms0:/PSP/GAME/OTHER_PRIVATE/memcard/slot1";
        }else if(!strcmp(mode,"locator_overlap_namespace")){
            cfg_mdir="ms0:/PSP/PS2RC/";strcpy(locator_source,cfg_mdir);locator_bad=1;check_source_namespace=1;
        }else if(!strcmp(mode,"locator_overlap_state")){
            cfg_mdir=bundle.state;strcpy(locator_source,cfg_mdir);locator_bad=1;check_source_namespace=1;
        }else if(!strcmp(mode,"locator_overlap_casefold")){
            cfg_mdir="ms0:/psp/ps2rc/fixture/";strcpy(locator_source,cfg_mdir);locator_bad=1;check_source_namespace=1;
        }else if(!strcmp(mode,"locator_overlap_sibling")){
            cfg_mdir="ms0:/PSP/PS2RC/FIX";strcpy(locator_source,cfg_mdir);check_source_namespace=1;
        }else CHECK(0,"known locator fixture");
        if(locator_source[0]){mkdirs(locator_source);char p[1200];snprintf(p,sizeof p,"%s/legacy",locator_source);legacy_fixture_file(p,"OLD",978307200);}
    }
    if(!strcmp(mode,"legacy_metadata")){strcpy(bundle.legacy,"ms0:/PSP/GAME/PS2RC_LEGACY/");mkdirs("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1");FILE*f=fopen("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/legacy","wb");fwrite("OLD",1,3,f);fclose(f);struct utimbuf u={978307200,978307200};utime("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/legacy",&u);}
    if(!strcmp(mode,"legacy_deep")){
        strcpy(bundle.legacy,"ms0:/PSP/GAME/PS2RC_LEGACY/");char p[1152]="ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1";mkdirs(p);
        for(int i=0;i<15;i++){strcat(p,"/ddddddddddddddddddddddddddddddd");mkdirs(p);}strcat(p,"/fffffffffffffffffffffffffffffff");legacy_fixture_file(p,"OLD",978307200);
    }
    if(!strcmp(mode,"legacy_recover")){
        strcpy(bundle.legacy,"ms0:/PSP/GAME/PS2RC_LEGACY/");mkdirs("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1");
        legacy_fixture_file("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/save","OLD",978307200);
        legacy_fixture_file("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/save._ps2rc_new","NEWLONG",978307200);
        legacy_fixture_file("ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/save._ps2rc_tmp","PART",1009843200);
    }
    if(!strcmp(mode,"budget"))budget=32;
    if(!strcmp(mode,"conflict"))valid_conflict();
    if(!strcmp(mode,"rounds"))fat_rename=1;
    if(!strcmp(mode,"sdk_broken_fallback"))sdk_load_error=0x80110306u;
    if(!strcmp(mode,"sdk_unknown_fatal"))sdk_load_error=0x80110305u;
    if(check_source_namespace)original_source_digest=source_digest(locator_source,0);
    int r=hle_native_bootstrap();
    if(check_source_namespace)CHECK(source_digest(locator_source,0)==original_source_digest,"source namespace/bytes/entry metadata unchanged; no new subtree");
    if(locator_bad||!strcmp(mode,"budget")||!strcmp(mode,"corrupt_both")||!strcmp(mode,"conflict")||!strcmp(mode,"sdk_unknown_fatal")||!strcmp(mode,"partial_native_only")){CHECK(r<0,"unreadable/conflicting source must not become new card");CHECK(!native_saves,"failed boot cannot overwrite native source");}
    else {
        CHECK(r==0,"bootstrap");
        if(!strcmp(mode,"blank"))CHECK(!native_saves,"blank local safety checkpoint must not claim native game save");
        else if(!strncmp(mode,"locator_",8)){
            if(locator_empty)CHECK(!native_saves,"explicit ENOENT is truly empty without fake native save");
            else if(!strcmp(mode,"locator_authoritative")){int fd=mc_open("save",1);CHECK(fd>=0&&mc_read(fd,G_BUF,10)==10&&!memcmp(hle_ram+G_BUF,"FIRST SAVE",10),"native/local source outranks legacy config");CHECK(mc_close(fd)==0,"close");}
            else {int fd=mc_open("legacy",1);CHECK(fd>=0&&mc_read(fd,G_BUF,3)==3&&!memcmp(hle_ram+G_BUF,"OLD",3),"explicit legacy locator imports original guest bytes");CHECK(mc_close(fd)==0,"close");}
        }
        else if(!strcmp(mode,"legacy_metadata")){CHECK(hle_mc_visit_committed(metadata,NULL)==0&&saw_legacy,"legacy committed metadata");}
        else if(!strcmp(mode,"legacy_deep")){CHECK(hle_mc_visit_committed(deep_metadata,NULL)==0&&saw_deep,"deep legacy metadata");}
        else if(!strcmp(mode,"legacy_recover")){
            int fd=mc_open("save",1);CHECK(fd>=0&&mc_read(fd,G_BUF,7)==7&&!memcmp(hle_ram+G_BUF,"NEWLONG",7),"recover complete NEW from clone only");CHECK(mc_close(fd)==0,"close");
            const char *sources[]={"save","save._ps2rc_new","save._ps2rc_tmp"};const char *expected[]={"OLD","NEWLONG","PART"};
            for(int i=0;i<3;i++){char p[256],data_[8]={0};snprintf(p,sizeof p,"ms0:/PSP/GAME/PS2RC_LEGACY/memcard/slot1/%s",sources[i]);FILE*f=fopen(p,"rb");CHECK(f&&fread(data_,1,strlen(expected[i]),f)==strlen(expected[i])&&!memcmp(data_,expected[i],strlen(expected[i])),"legacy original/temp bytes unchanged");fclose(f);struct stat st;CHECK(!stat(p,&st)&&st.st_mtime==(i==2?1009843200:978307200),"legacy source timestamps unchanged");}
        }
        else if(!strcmp(mode,"fd_pressure")){descriptor_pressure();game_running=1;write_guest("FIRST SAVE");game_running=0;CHECK(hle_native_finish()==0,"save completes with real descriptor pressure");CHECK(borrowed_released>0,"native IO releases cached disc descriptors on EMFILE");while(hle_psp_disc_close_lru());}
        else if(!strcmp(mode,"write_home")){game_running=1;write_guest("FIRST SAVE");CHECK(!native_saves,"no utility while game live");game_running=0;hle_exit_requested=1;CHECK(hle_native_finish()==0&&native_saves==1,"HOME exit publishes native data");}
        else if(!strcmp(mode,"read_native")){int fd=mc_open("save",1);CHECK(fd>=0&&mc_read(fd,G_BUF,10)==10&&!memcmp(hle_ram+G_BUF,"FIRST SAVE",10),"actual native-only restart restores game bytes");CHECK(mc_close(fd)==0,"close read");CHECK(hle_native_finish()==0&&!native_saves,"unchanged native source not rewritten");}
        else if(!strcmp(mode,"sdk_broken_fallback")){int fd=mc_open("save",1);CHECK(fd>=0&&mc_read(fd,G_BUF,10)==10&&!memcmp(hle_ram+G_BUF,"FIRST SAVE",10),"known SDK brokenA falls back to validB");CHECK(mc_close(fd)==0&&native_loads==2&&!native_saves,"known corruption fallback loads both and never overwrites unread source");}
        else if(!strcmp(mode,"rounds")){game_running=1;write_guest("ONE");write_guest("TWO");write_guest("THREE");game_running=0;CHECK(hle_native_finish()==0,"publish latest full local generation");}
        else if(!strcmp(mode,"checkpoint_budget")){
            budget=32;game_running=1;int fd=mc_open("save",0x203);CHECK(fd>=0,"faulted checkpoint open");memcpy(hle_ram+G_BUF,"WRONG",5);CHECK(mc_write(fd,G_BUF,5)==5,"physical staged bytes");CHECK(mc_close(fd)==-5&&hle_mc_checkpoint_failed(),"allocation failure fails guest and latches");
            CHECK(mc_mkdir("blocked")==-5,"later mutations refused");game_running=0;CHECK(hle_native_finish()<0&&!native_saves,"faulted work never mirrored native");
        }
    }
    if(locator_source[0]){char p[1200],data_[3];snprintf(p,sizeof p,"%s/legacy",locator_source);FILE*f=fopen(p,"rb");CHECK(f&&fread(data_,1,3,f)==3&&!memcmp(data_,"OLD",3),"legacy complete source bytes/hash retained");fclose(f);struct stat st;CHECK(!stat(p,&st)&&st.st_mtime==978307200,"legacy mtime retained");}
    CHECK(!forbidden_reads,"legacy resolver must not inspect unrelated projects or disc0");
    CHECK(!expected_locator||expected_locator_stats,"explicit missing locator was actually checked");
    CHECK(!allocated,"all temporary partition blocks freed");printf("PASS %s peak=%u saves=%d loads=%d\n",mode,peak,native_saves,native_loads);return 0;
}

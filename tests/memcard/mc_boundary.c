/* Actual libmc RPC regression cases; existing fixture helpers stay unchanged. */
#define main legacy_fixture_main
#include "mc_unit.c"
#undef main
#include <errno.h>
#include <unistd.h>

void hle_fn_sceMcRename(R5900Ctx *);
void hle_fn_sceMcFlush(R5900Ctx *);
void hle_fn_sceMcSetFileInfo(R5900Ctx *);
void hle_fn_sceMcUnformat(R5900Ctx *);
static int fail_rename, fail_remove, fail_close, fail_write, fail_list, fail_stat,short_write,fail_copy;
static int fail_dread,fail_dclose,fail_backendstat;
struct dirent *__real_readdir(DIR*);
struct dirent *__wrap_readdir(DIR *d) {
    if(fail_dread){errno=EIO;return NULL;}return __real_readdir(d);
}
int __real_closedir(DIR*);
int __wrap_closedir(DIR *d) {
    int r=__real_closedir(d);if(fail_dclose){errno=EIO;return -1;}return r;
}
int __real_stat(const char*,struct stat*);
int __wrap_stat(const char *p,struct stat *s) {
    if(fail_backendstat){errno=EACCES;return -1;}return __real_stat(p,s);
}
int __real_hle_plat_mc_rename(const char *,const char *);
int __wrap_hle_plat_mc_rename(const char *a,const char *b) {
    if (fail_rename) return -EIO;
    return __real_hle_plat_mc_rename(a,b);
}
int __real_hle_plat_mc_remove(const char *);
int __wrap_hle_plat_mc_remove(const char *p) {
    return fail_remove ? -EIO : __real_hle_plat_mc_remove(p);
}
int __real_close(int);
int __wrap_close(int fd) {
    int r=__real_close(fd);
    if(fail_close) { fail_close=0; errno=EIO; return -1; }
    return r;
}
ssize_t __real_pwrite(int,const void*,size_t,off_t);
ssize_t __wrap_pwrite(int fd,const void *p,size_t n,off_t off) {
    if(fail_write) { errno=ENOSPC; return -1; }
    if(fail_copy) {
        char link[64],target[1024];snprintf(link,sizeof link,"/proc/self/fd/%d",fd);
        ssize_t len=readlink(link,target,sizeof target-1);
        if(len>0) {target[len]=0;if(len>=4 && !strcmp(target+len-4,"/old")){errno=ENOSPC;return -1;}}
    }
    if(short_write && n) return __real_pwrite(fd,p,n-1,off);
    return __real_pwrite(fd,p,n,off);
}
int __real_hle_plat_mc_list(const char*,HleMcListFn,void*);
int __wrap_hle_plat_mc_list(const char *p,HleMcListFn fn,void *ctx) {
    return fail_list ? -EIO : __real_hle_plat_mc_list(p,fn,ctx);
}
int __real_hle_plat_mc_exists(const char*);
int __wrap_hle_plat_mc_exists(const char *p) {
    return fail_stat ? -EIO : __real_hle_plat_mc_exists(p);
}
static int mc_rename(const char *a,const char *b) {
    call(hle_fn_sceMcRename,4,0u,0u,str(a,0),str(b,1)); return sync_res(19);
}
static int mc_flush(int fd) { call(hle_fn_sceMcFlush,1,(uint32_t)fd); return sync_res(10); }
static void seed(void) {
    mkdir(card,0755); host_write("old","OLD",3); hle_mc_host_dir=card;
    CHECK(call(hle_fn_sceMcInit,1,0u)==0,"init");
}
static void t_rename_fail(void) {
    seed(); fail_rename=1;
    CHECK(mc_rename("old","new")<0,"failed physical rename must fail guest");
    CHECK(mc_open("old",1)>=0,"old indexed name retained");
    CHECK(mc_open("new",1)==-4,"new indexed name absent");
}
static void t_delete_fail(void) {
    seed(); fail_remove=1;
    CHECK(mc_delete("old")<0,"failed delete must fail guest");
    CHECK(mc_open("old",1)>=0,"failed delete retains index");
}
static void t_close_fail(void) {
    seed(); int fd=mc_open("old",0x203); CHECK(fd>=0,"open");
    memcpy(hle_ram+G_BUF,"NEW",3); CHECK(mc_write(fd,G_BUF,3)==3,"write");
    fail_close=1; CHECK(mc_close(fd)<0,"physical close failure must fail guest");
    CHECK(host_size("old")==3,"original retained");
    FILE *f; char p[1024],b[3];snprintf(p,sizeof p,"%s/old",card);f=fopen(p,"rb");
    CHECK(f && fread(b,1,3,f)==3 && !memcmp(b,"OLD",3),"old payload retained"); fclose(f);
}
static void t_flush(void) {
    seed(); int fd=mc_open("old",0x203);CHECK(fd>=0,"open");
    memcpy(hle_ram+G_BUF,"NEW",3); CHECK(mc_write(fd,G_BUF,3)==3,"write");
    CHECK(mc_flush(fd)==0,"flush");
    CHECK(host_size("old")==3 && host_has_tmp("")==0,"flush publishes and closes physical file");
    CHECK(mc_write(fd,G_BUF,3)==3 && mc_close(fd)==0,"flush keeps fd position and restages");
    CHECK(host_size("old")==6,"position kept after flush");
}
static HleMcEntryInfo entries[512];
static int nentries, checkpoints, checkpoint_error;
static int collect(void *ctx,const HleMcEntryInfo *e) {
    (void)ctx; CHECK(nentries<512,"entry capacity");entries[nentries++]=*e;return 0;
}
static void snapshot(void) {nentries=0;CHECK(hle_mc_visit_committed(collect,NULL)==0,"committed visitor");}
static HleMcEntryInfo *find(const char *p) {for(int i=0;i<nentries;i++)if(!strcmp(entries[i].path,p))return &entries[i];return NULL;}
static int checkpoint_cb(void *ctx) {(void)ctx;checkpoints++;snapshot();return checkpoint_error?-1:0;}
static void t_committed(void) {
    seed(); hle_mc_set_checkpoint(checkpoint_cb,NULL);
    int old=mc_open("old",0x203),a=mc_open("first",0x203),b=mc_open("second",0x203);
    CHECK(old>=0&&a>=0&&b>=0,"three independent writers");
    memcpy(hle_ram+G_BUF,"LONGER",6);
    CHECK(mc_write(old,G_BUF,6)==6 && mc_write(a,G_BUF,4)==4 && mc_write(b,G_BUF,5)==5,"staged writes");
    CHECK(mc_mkdir("durable")==0 && checkpoints==1,"mkdir checkpoint");
    CHECK(nentries==3 && find("old")->size==3 && !find("first") && !find("second"),"only committed old bytes and directory visible");
    CHECK(find("")->dir_slots==4,"pending file creates excluded from parent slots");
    CHECK(mc_close(a)==0 && checkpoints==2,"first durable close");
    CHECK(find("first")->size==4 && !find("second") && find("old")->size==3,"other writers retain old metadata");
    CHECK(find("")->dir_slots==5,"first publication adds one durable slot");
    CHECK(mc_flush(old)==0 && checkpoints==3 && find("old")->size==6,"flush checkpoint");
    CHECK(mc_close(b)==0 && checkpoints==4 && find("second")->size==5,"second publication");
    CHECK(mc_close(old)==0,"safe close after flush");
}
static void t_checkpoint_fault(void) {
    seed();hle_mc_set_checkpoint(checkpoint_cb,NULL);
    int pending=mc_open("pending",0x203);CHECK(pending>=0,"pending writer");
    checkpoint_error=1;
    CHECK(mc_mkdir("physical") == -5 && hle_mc_checkpoint_failed(),"failed checkpoint latches and fails triggering command");
    CHECK(host_size("physical")>=0,"raw mutation retained, no pretend rollback");
    CHECK(mc_mkdir("blocked")==-5 && mc_delete("old")==-5 && mc_rename("old","renamed")==-5,"later mutations blocked");
    CHECK(mc_write(pending,G_BUF,1)==-5 && mc_flush(pending)==-5,"writer and flush blocked");
    call(hle_fn_sceMcInit,1,0u);CHECK(hle_mc_checkpoint_failed(),"guest init cannot reset fault");
    int rd=mc_open("old",1);CHECK(rd>=0 && mc_read(rd,G_BUF,3)==3 && !memcmp(hle_ram+G_BUF,"OLD",3),"read allowed after fault");
    CHECK(mc_close(rd)==0 && mc_close(pending)==-5,"safe handle closes");
    CHECK(host_size("pending")<0,"faulted pending writer never published");
    CHECK(checkpoints==1,"no later callbacks");
    hle_mc_set_checkpoint(NULL,NULL);CHECK(!hle_mc_checkpoint_failed(),"privileged reset");
}
static int restored(void *ctx,const char *path,HleMcEntryInfo *e) {
    (void)ctx;
    if(!path[0]) {e->dir_slots=12;e->deleted_slots=4;e->ctime.year=1999;return 1;}
    if(!strcmp(path,"old")) {e->order=42;e->mode=0xA817;e->mtime.year=2001;e->ctime.year=1998;return 1;}
    return 0;
}
static void t_metadata(void) {
    mkdir(card,0755);host_write("old","OLD",3);hle_mc_host_dir=card;
    hle_mc_set_metadata_lookup(restored,NULL);
    uint8_t *ram=hle_ram;hle_ram=NULL;CHECK(hle_mc_prepare()==1,"prepare requires no guest RAM");hle_ram=ram;
    hle_mc_set_metadata_lookup(NULL,NULL);snapshot();
    CHECK(nentries==2 && find("")->dir_slots==12 && find("")->deleted_slots==4 && find("")->ctime.year==1999,"root bookkeeping restored");
    CHECK(find("old")->mode==0xA817 && find("old")->order==42 && find("old")->mtime.year==2001 && find("old")->ctime.year==1998,"file metadata restored");
    hle_mc_set_checkpoint(checkpoint_cb,NULL);CHECK(mc_mkdir("new")==0,"mkdir after restore");
    CHECK(find("new")->order>42 && find("")->dir_slots==12 && find("")->deleted_slots==3,"sequence and deleted slot reuse restored");
}
static void t_prepare_fail(void) {
    mkdir(card,0755);host_write("old","OLD",3);hle_mc_host_dir=card;
    if(!strcmp(mode,"list_fail"))fail_list=1;else fail_stat=1;
    CHECK(hle_mc_prepare()<0 && !hle_mc_inserted,"prepare propagates inaccessible source, never empty card");
}
static void t_short_write(void) {
    seed();int fd=mc_open("old",0x203);CHECK(fd>=0,"open");
    memcpy(hle_ram+G_BUF,"LONGER",6);short_write=1;
    CHECK(mc_write(fd,G_BUF,6)<0,"short write rejected");short_write=0;
    CHECK(mc_close(fd)<0,"failed staged write never published on close");
    CHECK(host_size("old")==3,"last complete payload retained");
}
static void t_format_fail(void) {
    seed();fail_remove=1;CHECK(mc_format()<0,"failed format must fail guest");
    CHECK(mc_open("old",1)>=0,"undeleted file retained in index");
}
static void t_copy_fail(void) {
    seed();int fd=mc_open("old",0x203);CHECK(fd>=0,"open");
    memcpy(hle_ram+G_BUF,"LONGER",6);CHECK(mc_write(fd,G_BUF,6)==6,"stage complete");
    fail_rename=fail_copy=1;CHECK(mc_close(fd)<0,"failed fallback copy rejected");
    CHECK(host_size("old._ps2rc_tmp")==6 && host_size("old._ps2rc_copy")==0,"complete last source and durable decision retained");
}
static void t_recover_copy(void) {
    hle_mc_host_dir=card;CHECK(hle_mc_prepare()==1,"recover copy decision");
    int fd=mc_open("old",1);CHECK(fd>=0 && mc_read(fd,G_BUF,6)==6 && !memcmp(hle_ram+G_BUF,"LONGER",6),"fresh process restores full checked candidate");
    CHECK(mc_close(fd)==0 && host_has_tmp("")==0 && host_size("old._ps2rc_copy")<0,"recovered source cleanup");
}
static void t_callbacks(void) {
    seed();hle_mc_set_checkpoint(checkpoint_cb,NULL);
    int fd=mc_open("old",2);CHECK(fd>=0 && mc_close(fd)==0 && checkpoints==1,"writer close callback");
    fd=mc_open("old",2);CHECK(fd>=0 && mc_flush(fd)==0 && checkpoints==2,"flush callback");
    CHECK(mc_close(fd)==0 && checkpoints==3,"close flushed writer callback");
    CHECK(mc_mkdir("folder")==0 && checkpoints==4,"mkdir callback");
    CHECK(mc_rename("old","renamed")==0 && checkpoints==5,"rename callback");
    memset(hle_ram+G_TBL,0,64);sw_(G_TBL+20,0x0807);
    call(hle_fn_sceMcSetFileInfo,5,0u,0u,str("renamed",0),G_TBL,4u);
    CHECK(sync_res(14)==0 && checkpoints==6 && (find("renamed")->mode&0x180F)==0x0807,"setinfo callback/metadata");
    CHECK(mc_delete("renamed")==0 && checkpoints==7 && !find("renamed"),"delete callback");
    CHECK(mc_format()==0 && checkpoints==8 && nentries==1 && hle_mc_is_formatted(),"format callback");
    call(hle_fn_sceMcUnformat,2,0u,0u);
    CHECK(sync_res(17)==0 && checkpoints==9 && nentries==1 && !hle_mc_is_formatted(),"unformat callback");
}
static void t_setinfo_dirty(void) {
    seed();snapshot();unsigned original_mode=find("old")->mode;
    hle_mc_set_checkpoint(checkpoint_cb,NULL);
    int fd=mc_open("old",0x203);CHECK(fd>=0,"dirty old writer");
    memset(hle_ram+G_TBL,0,64);hle_ram[G_TBL+12]=1;hle_ram[G_TBL+13]=1;sh_(G_TBL+14,2020);
    call(hle_fn_sceMcSetFileInfo,5,0u,0u,str("old",0),G_TBL,2u);
    CHECK(sync_res(14)==0,"set explicit mtime");
    CHECK(find("old")->size==3 && find("old")->mode==original_mode && find("old")->mtime.year==2020,"setinfo changes only requested committed fields, not pending writer metadata");
    CHECK(mc_close(fd)==0,"close");
}
static void ignore_entry(void *ctx,const char *n,int d,uint32_t s,const HleMcTime *m,const HleMcTime *c)
{ (void)ctx;(void)n;(void)d;(void)s;(void)m;(void)c; }
static void t_backend_errors(void) {
    seed();fail_dread=1;CHECK(__real_hle_plat_mc_list(card,ignore_entry,NULL)<0,"readdir IO cannot be successful empty list");fail_dread=0;
    fail_dclose=1;CHECK(__real_hle_plat_mc_list(card,ignore_entry,NULL)<0,"directory close errors propagate");fail_dclose=0;
    fail_backendstat=1;CHECK(__real_hle_plat_mc_list(card,ignore_entry,NULL)<0,"entry stat error cannot silently omit payload");
    CHECK(__real_hle_plat_mc_exists(card)<0,"permission error is distinct from absent path");fail_backendstat=0;
    CHECK(__real_hle_plat_mc_exists("/this_fixture_path_does_not_exist")==0,"ENOENT remains no entry");
}
static void t_format_pending(void) {
    seed();int fd=mc_open("pending",0x203);CHECK(fd>=0,"new pending writer");
    memcpy(hle_ram+G_BUF,"NEW",3);CHECK(mc_write(fd,G_BUF,3)==3,"pending bytes");
    CHECK(mc_format()==0,"format cancels pending writes and removes internal work files");
    CHECK(mc_close(fd)==-5 && host_has_tmp("")==0 && mc_getdir("/*",0,24)==0,"format invalidates handles and leaves empty card");
}
static void t_rename_writer(void) {
    seed();hle_mc_set_checkpoint(checkpoint_cb,NULL);
    int fd=mc_open("old",0x203);CHECK(fd>=0,"writer");
    memcpy(hle_ram+G_BUF,"LONGER",6);CHECK(mc_write(fd,G_BUF,6)==6,"write");
    CHECK(mc_rename("old","renamed")==0,"rename dirty writer");
    CHECK(find("renamed") && find("renamed")->size==3 && !find("old"),"renamed committed payload keeps old size until close");
    CHECK(mc_close(fd)==0 && find("renamed")->size==6 && host_size("renamed")==6,"later close finds renamed staging file");
}
int main(int argc,char **argv) {
    CHECK(argc==3,"mode and owned card path required"); mode=argv[1];snprintf(card,sizeof card,"%s",argv[2]);
    hle_ram_end=16u<<20;hle_ram=calloc(1,hle_ram_end);
    if(!strcmp(mode,"rename_fail"))t_rename_fail();
    else if(!strcmp(mode,"delete_fail"))t_delete_fail();
    else if(!strcmp(mode,"close_fail"))t_close_fail();
    else if(!strcmp(mode,"flush"))t_flush();
    else if(!strcmp(mode,"committed"))t_committed();
    else if(!strcmp(mode,"checkpoint_fault"))t_checkpoint_fault();
    else if(!strcmp(mode,"metadata"))t_metadata();
    else if(!strcmp(mode,"list_fail")||!strcmp(mode,"stat_fail"))t_prepare_fail();
    else if(!strcmp(mode,"short_write"))t_short_write();
    else if(!strcmp(mode,"format_fail"))t_format_fail();
    else if(!strcmp(mode,"copy_fail"))t_copy_fail();
    else if(!strcmp(mode,"recover_copy"))t_recover_copy();
    else if(!strcmp(mode,"callbacks"))t_callbacks();
    else if(!strcmp(mode,"setinfo_dirty"))t_setinfo_dirty();
    else if(!strcmp(mode,"backend_errors"))t_backend_errors();
    else if(!strcmp(mode,"format_pending"))t_format_pending();
    else if(!strcmp(mode,"rename_writer"))t_rename_writer();
    else CHECK(0,"unknown mode");
    printf("PASS %s\n",mode);return 0;
}

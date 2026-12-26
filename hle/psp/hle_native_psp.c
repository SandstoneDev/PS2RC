/* A full local checkpoint is acknowledged before libmc success. PSP utility is
 * intentionally confined to bootstrap/teardown: volatile RAM belongs to the game
 * in between. Native A/B are backup generations, never a second PS2 card slot. */
#include <pspkernel.h>
#include <pspiofilemgr.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include "hle.h"
#include "hle_cfg.h"
#include "hle_memcard.h"
#include "hle_card_store.h"
#include "hle_paths_psp.h"
#include "hle_savedata_psp.h"
#include "hle_native_psp.h"

static HleCsStore store;
static char card_root[512];
static uint64_t generation,native_generation[2],blank_generation;
static volatile int busy;
static int ready,failed,selected=-1;
static const char*slots[2]={"CARD1A","CARD1B"};
int hle_psp_disc_close_lru(void) __attribute__((weak));
int hle_psp_disc_close_lru_checked(void) __attribute__((weak));
/* Retry only the failed SDK sync (0x80020320 = no free descriptor). Each retry consumes one successfully closed owned
 * asset descriptor. */
int hle_psp_card_sync(const char *path){
 (void)path;
 for(unsigned attempt=0;;attempt++){
  int r=sceIoSync("ms0:",0),er=errno;
  if((uint32_t)r!=0x80020320u||attempt>=4||!hle_psp_disc_close_lru_checked){errno=er;return r;}
  int closed=hle_psp_disc_close_lru_checked();
  errno=er;if(closed<=0)return r;
 }
}
/* Reserve headroom before even the metadata-header opens. An empty asset cache is normal at bootstrap; an actual close
 * failure aborts before any new mutation. */
static int checkpoint_reserve(void){
 int saved=errno;
 for(unsigned i=0;i<2&&hle_psp_disc_close_lru_checked;i++){
  int closed=hle_psp_disc_close_lru_checked();
  if(closed<0)return -1;
  if(!closed)break;
 }
 errno=saved;return 0;
}
static void*card_open(void*ctx,const char*path,const char*mode){
 (void)ctx;FILE*f=fopen(path,mode);
 /* Real PSP has a small shared descriptor pool. Reuse the platform's locked
    disc-LRU recovery, rather than rejecting a durable save because assets
    currently occupy the pool. Never close unknown or utility descriptors. */
 for(unsigned i=0;!f&&i<4&&(errno==EMFILE||errno==ENFILE)&&hle_psp_disc_close_lru;i++){
  if(!hle_psp_disc_close_lru())break;f=fopen(path,mode);
 }
 return f;
}
static unsigned char scratch[8192] __attribute__((aligned(64)));
int hle_native_busy(void){return busy;}
const char*hle_native_card_root(void){return ready||card_root[0]?card_root:NULL;}
static int cancelled(void){return hle_exit_requested;}
typedef struct{SceUID uid;HleStEntry*entries;unsigned cap,count;} Entries;
static void release_entries(Entries*a){if(a->uid>=0)sceKernelFreePartitionMemory(a->uid);a->uid=-1;a->entries=0;}
static unsigned file_count(const char*p){
 unsigned char h[48];SceUID f=sceIoOpen(p,PSP_O_RDONLY,0);if(f<0)return (unsigned)f==0x80010002u?0:HLE_ST_MAX_ENTRIES;
 int n=sceIoRead(f,h,sizeof h),c=sceIoClose(f);if(n!=48||c<0||memcmp(h,"P2RCSAVE",8))return HLE_ST_MAX_ENTRIES;
 unsigned count=h[26]|(unsigned)h[27]<<8;return count&&count<=HLE_ST_MAX_ENTRIES?count:HLE_ST_MAX_ENTRIES;
}
static int alloc_entries(Entries*a,unsigned count){
 memset(a,0,sizeof *a);a->uid=-1;a->cap=count?count:1;
 for(int i=0;i<2;i++){char p[512];snprintf(p,sizeof p,"%s/checkpoints/%s.BIN",store.root,slots[i]);unsigned c=file_count(p);if(c>a->cap)a->cap=c;}
 if(a->cap>HLE_ST_MAX_ENTRIES)return -1;
 a->uid=sceKernelAllocPartitionMemory(2,"card_metadata",PSP_SMEM_High,a->cap*sizeof *a->entries,0);if(a->uid<0)return -1;
 a->entries=sceKernelGetBlockHeadAddr(a->uid);memset(a->entries,0,a->cap*sizeof *a->entries);return 0;
}
static int count_entry(void*ctx,const HleMcEntryInfo*e){(void)e;unsigned*n=ctx;return ++*n>HLE_ST_MAX_ENTRIES?-1:0;}
static HleStDate st_date(HleMcTime a){HleStDate b={a.sec,a.min,a.hour,a.day,a.month,a.year};return b;}
static HleMcTime mc_date(HleStDate a){HleMcTime b={a.sec,a.min,a.hour,a.day,a.month,a.year};return b;}
static int fill_entry(void*ctx,const HleMcEntryInfo*in){Entries*a=ctx;if(a->count>=a->cap)return -1;HleStEntry*e=&a->entries[a->count++];
 strcpy(e->path,in->path);e->size=in->size;e->order=in->order;e->mode=in->mode;e->is_dir=(uint8_t)in->is_dir;e->dir_slots=in->dir_slots;e->deleted_slots=in->deleted_slots;e->ctime=st_date(in->ctime);e->mtime=st_date(in->mtime);return 0;}
static int lookup(void*ctx,const char*p,HleMcEntryInfo*out){Entries*a=ctx;for(unsigned i=0;i<a->count;i++)if(!strcmp(a->entries[i].path,p)){
 HleStEntry*e=&a->entries[i];if(out->size!=e->size||!!out->is_dir!=!!e->is_dir)return -1;
 out->order=e->order;out->mode=e->mode;out->dir_slots=e->dir_slots;out->deleted_slots=e->deleted_slots;out->ctime=mc_date(e->ctime);out->mtime=mc_date(e->mtime);return 1;}return -1;}
typedef struct{FILE*f;char path[1152];int error;} Reader;
static int reader_close(Reader*r){int rc=0;if(r->f){rc=fclose(r->f);r->f=0;}if(rc)r->error=1;return r->error?-1:0;}
static int64_t read_data(void*ctx,const char*path,uint32_t off,void*dst,uint32_t n){Reader*r=ctx;char p[1152];if(snprintf(p,sizeof p,"%s%s",card_root,path)>=(int)sizeof p)return -1;
 if(!r->f||strcmp(p,r->path)){if(reader_close(r)<0)return -1;r->f=card_open(0,p,"rb");if(!r->f)return -1;strcpy(r->path,p);}
 if(fseek(r->f,(long)off,SEEK_SET))return -1;return (int64_t)fread(dst,1,n,r->f);
}
static int checkpoint(void*ctx){(void)ctx;unsigned count=0;Entries a;HleCsChoice choice;Reader reader={0};uint64_t next;
 if(failed)return -1;
 if(checkpoint_reserve()<0){failed=1;LOG("native-card: checkpoint FAILED (no free descriptor)\n");return -1;}
 if(hle_mc_visit_committed(count_entry,&count)<0||alloc_entries(&a,count)<0)return -1;
 int r=hle_mc_visit_committed(fill_entry,&a);if(!r)r=hle_st_next_generation(generation,&next);
 if(!r)r=hle_cs_publish(&store,hle_paths_bundle()->game_id,next,hle_mc_is_formatted(),a.entries,a.count,a.cap,read_data,&reader,&choice,scratch,sizeof scratch);
 if(reader_close(&reader)<0)r=-1;if(!r){selected=choice.selected;generation=choice.summary[selected].generation;}
 release_entries(&a);if(r<0){failed=1;LOG("native-card: checkpoint FAILED (%d); preserving previous complete generation\n",r);}else LOG("native-card: checkpoint generation=%llu slot=%d committed\n",(unsigned long long)generation,selected);
 return r;
}
typedef struct{unsigned char*p;unsigned n;} Memory;
static int64_t memory_read(void*c,uint32_t off,void*p,uint32_t n){Memory*m=c;if(off>m->n||n>m->n-off)return -1;memcpy(p,m->p+off,n);return n;}
static int native_path(int slot,char*p,size_t n){int k=snprintf(p,n,"ms0:/PSP/SAVEDATA/%s%s/DATA.BIN",hle_paths_bundle()->game_name,slots[slot]);return k<0||(size_t)k>=n?-1:0;}
static void*allocate(unsigned n,const char*name,SceUID*id){*id=sceKernelAllocPartitionMemory(2,name,PSP_SMEM_High,n?n:1,0);return *id<0?0:sceKernelGetBlockHeadAddr(*id);}
static int native_load(int slot){
 char p[512];SceIoStat st;if(native_path(slot,p,sizeof p)<0)return -1;int r=sceIoGetstat(p,&st);
 if(r<0){
  if((unsigned)r!=0x80010002u)return HLE_ST_IO;
  char *slash=strrchr(p,'/');if(!slash)return HLE_ST_IO;*slash=0;
  r=sceIoGetstat(p,&st);
  if(r<0)return (unsigned)r==0x80010002u?HLE_ST_MISSING:HLE_ST_IO;
  return FIO_S_ISDIR(st.st_mode)?HLE_ST_FORMAT:HLE_ST_IO;
 }
 if(st.st_size<48||st.st_size>HLE_ST_MAX_BYTES)return HLE_ST_FORMAT;
 SceUID id;unsigned size=(unsigned)st.st_size,actual=0;void*data=allocate(size,"native_load",&id);if(!data)return -1;
 const HleBundle*b=hle_paths_bundle();busy=1;
 r=hle_savedata_run(0,b->game_name,slots[slot],b->key,b->title,data,size,&actual,0,0,cancelled);busy=0;
 /* AUTOLOAD's explicit broken-data result may fall back to the other complete
    generation. Access/eject/unknown errors cannot become a new blank card. */
 if(r<0)r=(unsigned)r==0x80110306u?HLE_ST_FORMAT:HLE_ST_IO;
 if(!r){Memory m={data,actual};HleStIO io={&m,memory_read,0};Entries a;HleStSummary summary;
  unsigned count=actual>=28?((unsigned char*)data)[26]|(unsigned)((unsigned char*)data)[27]<<8:0;
  if(!count||count>HLE_ST_MAX_ENTRIES)r=HLE_ST_FORMAT;
  else if(alloc_entries(&a,count)<0)r=HLE_ST_IO;
  else{r=hle_st_decode(&io,actual,b->game_id,a.entries,a.cap,&summary,scratch,sizeof scratch);
   if(!r){native_generation[slot]=summary.generation;HleCsChoice choice;r=hle_cs_import(&store,&io,actual,b->game_id,a.entries,a.cap,&choice,scratch,sizeof scratch);}
   release_entries(&a);}
 }
 sceKernelFreePartitionMemory(id);LOG("native-card: AUTOLOAD %s result=%08x bytes=%u\n",slots[slot],(unsigned)r,actual);return r;
}
static int native_save(int honor_cancel){
 const HleBundle*b=hle_paths_bundle();if(selected<0)return -1;
 int slot=native_generation[0]<=native_generation[1]?0:1;
 char path[512];snprintf(path,sizeof path,"%s/checkpoints/%s.BIN",store.root,slots[selected]);HleCsFile f;
 int r=hle_cs_file_open(&store,&f,path,0);if(r<0)return r;
 unsigned size=f.size,actual=size;SceUID id=-1,icon_id=-1;void*data=allocate(size,"native_save",&id);void*icon=0;unsigned icon_size=0;
 if(!data)r=-1;else if(f.io.read(f.io.ctx,0,data,size)!=size)r=-1;
 char icon_path[512];if(!r&&hle_paths_asset("SAVEICON.PNG",icon_path,sizeof icon_path)==0){SceIoStat st;
  if(sceIoGetstat(icon_path,&st)<0||st.st_size<8||st.st_size>256*1024)r=-1;
  else{icon_size=(unsigned)st.st_size;icon=allocate(icon_size,"save_icon",&icon_id);SceUID fd=icon?sceIoOpen(icon_path,PSP_O_RDONLY,0):-1;
   if(fd<0)r=-1;else{if(sceIoRead(fd,icon,icon_size)!=icon_size)r=-1;if(sceIoClose(fd)<0)r=-1;}}
 }else if(!r)r=-1;
 if(!r){busy=1;r=hle_savedata_run(1,b->game_name,slots[slot],b->key,b->title,data,size,&actual,icon,icon_size,honor_cancel?cancelled:0);
  if(!r){memset(data,0,size);actual=0;r=hle_savedata_run(0,b->game_name,slots[slot],b->key,b->title,data,size,&actual,0,0,0);
   if(!r){Memory m={data,actual};HleStIO io={&m,memory_read,0};int equal=hle_st_compare(&f.io,size,&io,actual,scratch,sizeof scratch);r=equal==1?0:equal<0?equal:HLE_ST_CONFLICT;}}
  busy=0;
 }
 if(hle_cs_file_close(&f,0)<0)r=-1;if(icon_id>=0)sceKernelFreePartitionMemory(icon_id);if(id>=0)sceKernelFreePartitionMemory(id);
 if(!r)native_generation[slot]=generation;
 LOG("native-card: AUTOSAVE %s generation=%llu verified-real-AUTOLOAD=%d result=%08x\n",slots[slot],(unsigned long long)generation,!r,(unsigned)r);return r;
}
/* Clone legacy files BEFORE libmc recovery sees them. Even old orphan stages are
 * copied byte-for-byte; only the owned clone may promote/delete those stages. */
typedef struct{Entries*a;const char*prefix;int error;} LegacyList;
static void legacy_collect(void*ctx,const char*name,int is_dir,uint32_t size,const HleMcTime*mtime,const HleMcTime*ctime){
 LegacyList*l=ctx;if(l->error)return;if(l->a->count>=l->a->cap){l->error=1;return;}HleStEntry*e=&l->a->entries[l->a->count++];
 if(snprintf(e->path,sizeof e->path,"%s%s",l->prefix,name)>=(int)sizeof e->path){l->error=1;return;}
 e->is_dir=(uint8_t)is_dir;e->size=size;e->mtime=st_date(*mtime);e->ctime=st_date(*ctime);
}
static int legacy_lookup(void*ctx,const char*p,HleMcEntryInfo*out){
 Entries*a=ctx;HleStEntry*chosen=0;char staged[1152];
 /* Recovery prefers a complete _new, or the tmp selected by a durable copy
    decision. The OS timestamps on the cloned/recovered files are irrelevant. */
 const char*suffixes[]={"._ps2rc_new","._ps2rc_tmp",""};
 for(unsigned k=0;k<3&&!chosen;k++){
  if(snprintf(staged,sizeof staged,"%s%s",p,suffixes[k])>=(int)sizeof staged)return -1;
  if(k==1){char decision[1152];int found=0;if(snprintf(decision,sizeof decision,"%s._ps2rc_copy",p)>=(int)sizeof decision)return -1;
   for(unsigned j=0;j<a->count;j++)if(!strcmp(a->entries[j].path,decision))found=1;if(!found)continue;}
  for(unsigned j=0;j<a->count;j++)if(!strcmp(a->entries[j].path,staged))chosen=&a->entries[j];
 }
 if(!chosen)return 0;if(chosen->size!=out->size||!!chosen->is_dir!=!!out->is_dir)return -1;
 out->ctime=mc_date(chosen->ctime);out->mtime=mc_date(chosen->mtime);return 1;
}
static int clone_source_overlaps(const char *source,const char *dest){
 size_t n=strlen(source),m=strlen(dest);
 while(n&&source[n-1]=='/')n--;
 while(m&&dest[m-1]=='/')m--;
 if(!n||n>m)return 0;
 for(size_t i=0;i<n;i++){
  unsigned char a=(unsigned char)source[i],b=(unsigned char)dest[i];
  if(a>='A'&&a<='Z')a=(unsigned char)(a+32);
  if(b>='A'&&b<='Z')b=(unsigned char)(b+32);
  if(a!=b)return 0;
 }
 return n==m||dest[n]=='/';
}
static int clone_tree(const char*source,const char*dest,unsigned depth,uint64_t*bytes,Entries*metadata,const char*prefix){
 /* Before mkdir or enumeration: a writable work tree inside the selected read-only source would otherwise
    become part of that source and recursively clone itself. Compare PSP path identity, not a raw prefix. */
 if(clone_source_overlaps(source,dest))return HLE_ST_FORMAT;
 if(depth>16||sceIoMkdir(dest,0777)<0)return -1;
 LegacyList times={metadata,prefix,0};if(hle_plat_mc_list(source,legacy_collect,&times)<0||times.error)return -1;
 SceUID dir=sceIoDopen(source);if(dir<0)return -1;SceIoDirent e;int rc=0;
 for(;;){memset(&e,0,sizeof e);int n=sceIoDread(dir,&e);if(n<=0){if(n<0)rc=-1;break;}
  if(!strcmp(e.d_name,".")||!strcmp(e.d_name,".."))continue;
  if(strchr(e.d_name,'/')||strchr(e.d_name,'\\')||strchr(e.d_name,':')){rc=-1;break;}
  char src[1152],dst[1152];if(snprintf(src,sizeof src,"%s/%s",source,e.d_name)>=(int)sizeof src||snprintf(dst,sizeof dst,"%s/%s",dest,e.d_name)>=(int)sizeof dst){rc=-1;break;}
  if(FIO_S_ISDIR(e.d_stat.st_mode)){char relative[512];if(snprintf(relative,sizeof relative,"%s%s/",prefix,e.d_name)>=(int)sizeof relative||clone_tree(src,dst,depth+1,bytes,metadata,relative)<0){rc=-1;break;}}
  else if(FIO_S_ISREG(e.d_stat.st_mode)){if(e.d_stat.st_size<0||e.d_stat.st_size>HLE_ST_MAX_BYTES||(*bytes+=(uint64_t)e.d_stat.st_size)>2u*HLE_ST_MAX_BYTES){rc=-1;break;}
   SceUID in=sceIoOpen(src,PSP_O_RDONLY,0),out=sceIoOpen(dst,PSP_O_WRONLY|PSP_O_CREAT|PSP_O_EXCL,0777);int64_t total=0;
   if(in<0||out<0)rc=-1;while(!rc){int k=sceIoRead(in,scratch,sizeof scratch);if(k<0){rc=-1;break;}if(!k)break;total+=k;if(sceIoWrite(out,scratch,k)!=k)rc=-1;}
   if(in>=0&&sceIoClose(in)<0)rc=-1;if(out>=0&&sceIoClose(out)<0)rc=-1;if(total!=e.d_stat.st_size)rc=-1;
   /* Full source/destination readback, independently reopened after close. */
   in=sceIoOpen(src,PSP_O_RDONLY,0);out=sceIoOpen(dst,PSP_O_RDONLY,0);if(in<0||out<0)rc=-1;
   while(!rc){unsigned half=sizeof scratch/2;int a=sceIoRead(in,scratch,half),b=sceIoRead(out,scratch+half,half);if(a<0||a!=b||(a&&memcmp(scratch,scratch+half,a)))rc=-1;if(a<=0)break;}
   if(in>=0&&sceIoClose(in)<0)rc=-1;if(out>=0&&sceIoClose(out)<0)rc=-1;
   if(rc)break;
  }else{rc=-1;break;}
 }if(sceIoDclose(dir)<0)rc=-1;return rc;
}

static int legacy_prefix(const char *path,const char *prefix){
 for(;*prefix;path++,prefix++){
  unsigned char a=(unsigned char)*path,b=(unsigned char)*prefix;
  if(a>='A'&&a<='Z')a=(unsigned char)(a+32);
  if(b>='A'&&b<='Z')b=(unsigned char)(b+32);
  if(a!=b)return 0;
 }
 return 1;
}
/* Locators are exact read-only paths, never glob patterns or places to search.
   A descriptor or old cfg cannot redirect this port's migration into another project. */
static int legacy_shape(const char *path,int absolute){
 if(!path||!path[0])return 0;
 if(absolute){if(!legacy_prefix(path,"ms0:/"))return 0;}
 else if(path[0]=='/')return 0;
 const char *start=path+(absolute?5:0);
 for(const char *p=start;;p++){
  unsigned char c=(unsigned char)*p;
  if(!c||c=='/'){
   size_t n=(size_t)(p-start);
   if(!n){if(!c&&p>path&&p[-1]=='/')break;return 0;}
   if((n==1&&start[0]=='.')||(n==2&&start[0]=='.'&&start[1]=='.'))return 0;
   if(!c)break;start=p+1;
  }else if(c<32||c==127||c==':'||c=='\\'||c=='*'||c=='?'||c=='<'||c=='>'||c=='|'||c=='"')return 0;
 }
 return 1;
}
static int legacy_owned(const char *path){
 if(!legacy_shape(path,1))return 0;
 if(legacy_prefix(path,"ms0:/PSP/GAME/PS2RC_"))return 1;
 const HleBundle*b=hle_paths_bundle();
 if(!b->iso){
  char own[256];snprintf(own,sizeof own,"%s",hle_paths_asset_root());size_t n=strlen(own);
  if(n&&own[n-1]=='/')own[--n]=0;
  if(n>14&&legacy_shape(own,1)&&legacy_prefix(own,"ms0:/PSP/GAME/")&&!strchr(own+14,'/')&&
     legacy_prefix(path,own)&&(path[n]==0||path[n]=='/'))return 1;
 }
 const char *root="ms0:/PSP/PS2RC";
 return legacy_prefix(path,root)&&(path[strlen(root)]==0||path[strlen(root)]=='/');
}
static int legacy_join(char *out,size_t capacity,const char *base,const char *relative){
 int n=snprintf(out,capacity,"%s%s%s",base,base[strlen(base)-1]=='/'?"":"/",relative);
 return n<0||(size_t)n>=capacity?HLE_ST_LIMIT:legacy_owned(out)?1:HLE_ST_FORMAT;
}
/* Applied only after BOTH authoritative native/local stores are truly absent. The old backend's explicit
   memcard_dir wins; otherwise disc_dir describes a shared old data folder. Relative configured paths
   belong to the descriptor's old EBOOT, or the current EBOOT when no old locator exists. An ISO supplies no
   implicit card source; a relative explicit locator without an old EBOOT is an error, never disc0 IO. */
static int legacy_source(const HleBundle *bundle,char *out,size_t capacity){
 const char *mdir=hle_cfg_get("memcard_dir"),*ddir=hle_cfg_get("disc_dir");
 const char *base=bundle->legacy[0]?bundle->legacy:bundle->iso?NULL:hle_paths_asset_root();
 out[0]=0;
 if(mdir&&mdir[0]){
  if(strchr(mdir,':')){
   int n=snprintf(out,capacity,"%s",mdir);
   return n<0||(size_t)n>=capacity?HLE_ST_LIMIT:legacy_owned(out)?1:HLE_ST_FORMAT;
  }
  if(!legacy_shape(mdir,0)||!base||!legacy_owned(base))return HLE_ST_FORMAT;
  return legacy_join(out,capacity,base,mdir);
 }
 if(ddir&&ddir[0]){
  if(strchr(ddir,':')){
   if(!legacy_owned(ddir))return HLE_ST_FORMAT;
   return legacy_join(out,capacity,ddir,"memcard/slot1");
  }
  if(!legacy_shape(ddir,0)||!base||!legacy_owned(base))return HLE_ST_FORMAT;
  int n=snprintf(out,capacity,"%s%s%s%smemcard/slot1",base,base[strlen(base)-1]=='/'?"":"/",
                 ddir,ddir[strlen(ddir)-1]=='/'?"":"/");
  return n<0||(size_t)n>=capacity?HLE_ST_LIMIT:legacy_owned(out)?1:HLE_ST_FORMAT;
 }
 /* No configured old directory means no source to guess. Current package assets are only a base for an
    explicitly relative configured path; fresh products may use any output folder without importing contents. */
 if(!bundle->legacy[0])return 0;
 base=bundle->legacy;
 if(!legacy_owned(base))return HLE_ST_FORMAT;
 return legacy_join(out,capacity,base,"memcard/slot1");
}
static int fresh_work_root(const HleBundle*b,char*out,size_t capacity){
 uint64_t stamp=sceKernelGetSystemTimeWide();
 /* Time can repeat after a cold boot (and wraps in older 32-bit names). Never
    reuse a previous live/failed tree just because the clock repeated. */
 for(unsigned attempt=0;attempt<1024;attempt++){
  int n=snprintf(out,capacity,"%swork_%016llx_%u",b->state,(unsigned long long)stamp,attempt);
  if(n<0||(size_t)n>=capacity)return HLE_ST_LIMIT;
  SceIoStat st;int r=sceIoGetstat(out,&st);
  if((unsigned)r==0x80010002u)return 0;
  if(r<0)return HLE_ST_IO;
 }
 return HLE_ST_LIMIT;
}
int hle_native_bootstrap(void){
 if(!hle_paths_bundle()->enabled)return 0;const char*enabled=hle_cfg_get("memcard");if(enabled&&!atoi(enabled))return 0;
 const HleBundle*b=hle_paths_bundle();HleCsFs fs=*hle_cs_default_fs();fs.open=card_open;
 if(hle_cs_init(&store,b->state,&fs)<0)return -1;
 int load[2];for(int i=0;i<2;i++){load[i]=native_load(i);if(hle_exit_requested)return -1;if(load[i]==HLE_ST_IDENTITY||load[i]==HLE_ST_IO||load[i]==HLE_ST_CONFLICT)return load[i];}
 Entries a;if(alloc_entries(&a,1)<0)return -1;HleCsChoice choice;int r=hle_cs_scan(&store,b->game_id,a.entries,a.cap,&choice,scratch,sizeof scratch);
 char dest[512];
 if(fresh_work_root(b,dest,sizeof dest)<0){release_entries(&a);return -1;}
 if(!r){HleStSummary summary;r=hle_cs_restore(&store,choice.selected,b->game_id,dest,a.entries,a.cap,&summary,scratch,sizeof scratch);
  if(!r){a.count=summary.count;generation=summary.generation;selected=choice.selected;hle_mc_set_metadata_lookup(lookup,&a);
   if(!summary.formatted){char mark[512];snprintf(mark,sizeof mark,"%s/_ps2rc_unformatted",dest);SceUID f=sceIoOpen(mark,PSP_O_WRONLY|PSP_O_CREAT|PSP_O_EXCL,0777);if(f<0||sceIoClose(f)<0)r=-1;}}}
 else if(r==HLE_ST_MISSING){
  /* A corrupt native source is never silently treated as a new empty card. */
  if(load[0]!=HLE_ST_MISSING||load[1]!=HLE_ST_MISSING)r=-1;
  else{char old[1152];int locator=legacy_source(b,old,sizeof old);
   if(locator<0)r=locator;
   else{
    SceIoStat st;int exists=locator?sceIoGetstat(old,&st):(int)0x80010002u;
    if(exists>=0){uint64_t bytes=0;release_entries(&a);r=alloc_entries(&a,HLE_ST_MAX_ENTRIES);
     if(!r)r=FIO_S_ISDIR(st.st_mode)?clone_tree(old,dest,0,&bytes,&a,""):-1;
     if(!r)hle_mc_set_metadata_lookup(legacy_lookup,&a);}
    else r=(unsigned)exists==0x80010002u?sceIoMkdir(dest,0777):-1;
   }
  }
 }
 if(!r){snprintf(card_root,sizeof card_root,"%s/",dest);r=hle_mc_prepare()==1?0:-1;}
 hle_mc_set_metadata_lookup(0,0);release_entries(&a);if(r<0){failed=1;return r;}
 ready=1;hle_mc_set_checkpoint(checkpoint,0);
 if(selected<0&&checkpoint(0)<0)return -1;
 unsigned count=0;if(hle_mc_visit_committed(count_entry,&count)<0)return -1;
 if(generation==1&&count==1&&hle_mc_is_formatted()&&!native_generation[0]&&!native_generation[1])blank_generation=generation;
 if(generation!=blank_generation&&generation>native_generation[0]&&generation>native_generation[1]){r=native_save(1);if(r<0){failed=1;return r;}}
 LOG("native-card: READY identity=%s generation=%llu work=%s old sources untouched\n",b->game_id,(unsigned long long)generation,card_root);return 0;
}
int hle_native_finish(void){
 if(!ready)return 0;if(failed||hle_mc_checkpoint_failed())return -1;
 if(generation==blank_generation||generation==native_generation[0]||generation==native_generation[1])return 0;
 /* No extra checkpoint here: dirty guest writers must remain uncommitted. */
 return native_save(0);
}

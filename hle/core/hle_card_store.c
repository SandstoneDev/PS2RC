/* Local A/B checkpoints. Every public write targets caller-owned derived paths.
 * Sources and selected generations are never deleted or modified. */
#include "hle_card_store.h"
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#include <errno.h>
#include <sys/stat.h>
#include <unistd.h>
#ifndef __PSP__
#include <fcntl.h>
#endif
#ifdef __PSP__
#include <pspiofilemgr.h>
/* Descriptor-pressure recovery (hle_native_psp.c); absent in builds without native saves. */
int hle_psp_card_sync(const char *path) __attribute__((weak));
static int card_sync(void){return hle_psp_card_sync?hle_psp_card_sync("ms0:"):sceIoSync("ms0:",0);}
#endif

#define CS_PATH HLE_CS_PATH_MAX
static void *fs_open(void *c,const char*p,const char*m){(void)c;return fopen(p,m);}
static int64_t fs_read(void*c,void*f,void*p,uint32_t n){(void)c;FILE*stream=f;size_t r=fread(p,1,n,stream);return ferror(stream)?-1:(int64_t)r;}
static int64_t fs_write(void*c,void*f,const void*p,uint32_t n){(void)c;return(int64_t)fwrite(p,1,n,f);}
static int fs_seek(void*c,void*f,uint32_t n){(void)c;return fseek(f,(long)n,SEEK_SET)?HLE_ST_IO:0;}
static int fs_flush(void*c,void*f){
 (void)c;if(fflush(f))return HLE_ST_IO;
#ifdef __PSP__
 return card_sync()<0?HLE_ST_IO:0;
#else
 return fsync(fileno(f))?HLE_ST_IO:0;
#endif
}
static int fs_close(void*c,void*f){(void)c;return fclose(f)?HLE_ST_IO:0;}
static int fs_stat(void*c,const char*p,uint32_t*size,int*directory){
 (void)c;struct stat s;
#ifdef __PSP__
 int r=stat(p,&s);
#else
 int r=lstat(p,&s);
#endif
 if(r)return errno==ENOENT?HLE_ST_MISSING:HLE_ST_IO;
 if(!S_ISREG(s.st_mode)&&!S_ISDIR(s.st_mode))return HLE_ST_IO;
 if(s.st_size<0||(uint64_t)s.st_size>UINT32_MAX)return HLE_ST_IO;
 *size=S_ISDIR(s.st_mode)?0:(uint32_t)s.st_size;*directory=S_ISDIR(s.st_mode)?1:0;return 0;
}
static int fs_mkdir(void*c,const char*p){
 (void)c;
#ifdef __PSP__
 return sceIoMkdir(p,0777)<0?HLE_ST_IO:0;
#else
 return mkdir(p,0700)?HLE_ST_IO:0;
#endif
}
#ifndef __PSP__
static int sync_parent(const char*p){
 char parent[CS_PATH];size_t len=strlen(p);if(len>=sizeof parent)return HLE_ST_LIMIT;
 memcpy(parent,p,len+1);char*slash=strrchr(parent,'/');
 if(!slash)memcpy(parent,".",2);else if(slash==parent)slash[1]=0;else *slash=0;
 int fd=open(parent,O_RDONLY|O_DIRECTORY);if(fd<0)return HLE_ST_IO;
 int rc=fsync(fd)?HLE_ST_IO:0;if(close(fd))rc=HLE_ST_IO;return rc;
}
#endif
static int fs_rename(void*c,const char*a,const char*b){
 (void)c;if(rename(a,b))return HLE_ST_IO;
#ifdef __PSP__
 return card_sync()<0?HLE_ST_IO:0;
#else
 int rc=sync_parent(b);if(rc)return rc;return sync_parent(a);
#endif
}
static int fs_remove(void*c,const char*p){(void)c;return remove(p)?HLE_ST_IO:0;}
static const HleCsFs default_fs={NULL,fs_open,fs_read,fs_write,fs_seek,fs_flush,fs_close,fs_stat,fs_mkdir,fs_rename,fs_remove};
const HleCsFs *hle_cs_default_fs(void){return &default_fs;}

static size_t bounded(const char*p,size_t n){size_t i=0;if(!p)return n;while(i<n&&p[i])i++;return i;}
static int path_shape(const char*p){
 if(!p||!*p)return 0;
 const char*start=p;
 for(const char*q=p;;q++)if(!*q||*q=='/'){
  size_t n=(size_t)(q-start);if((n==1&&start[0]=='.')||(n==2&&start[0]=='.'&&start[1]=='.'))return 0;
  if(!*q)break;start=q+1;
 }
 return strchr(p,'\\')==NULL;
}
static int writable_path(const char*p){
 if(!path_shape(p))return 0;
 static const char ban[]="disc0:";unsigned i=0;
 while(ban[i]&&p[i]){char c=p[i];if(c>='A'&&c<='Z')c=(char)(c+32);if(c!=ban[i])break;i++;}
 return ban[i]!=0;
}
int hle_cs_init(HleCsStore*s,const char*root,const HleCsFs*fs){
 if(!s||!root||!writable_path(root))return HLE_ST_FORMAT;
 size_t n=bounded(root,sizeof s->root);if(!n||n>=sizeof s->root)return HLE_ST_LIMIT;
 const HleCsFs*f=fs?fs:&default_fs;
 if(!f->open||!f->read||!f->write||!f->seek||!f->flush||!f->close||!f->stat||!f->mkdir||!f->rename)return HLE_ST_FORMAT;
 memset(s,0,sizeof*s);memcpy(s->root,root,n+1);s->fs=*f;
 while(n>1&&s->root[n-1]=='/'&&s->root[n-2]!=':')s->root[--n]=0;
 return 0;
}
static int join(char*out,size_t cap,const char*root,const char*rel){
 int n=snprintf(out,cap,"%s%s%s",root,root[strlen(root)-1]=='/'?"":"/",rel);
 return n<0||(size_t)n>=cap?HLE_ST_LIMIT:0;
}
static int slot_path(HleCsStore*s,int slot,char*out,size_t n){
 if(slot<0||slot>1)return HLE_ST_FORMAT;
 return join(out,n,s->root,slot?"checkpoints/CARD1B.BIN":"checkpoints/CARD1A.BIN");
}
static int mkdir_one(HleCsStore*s,const char*p){
 uint32_t size;int dir;int rc=s->fs.stat(s->fs.ctx,p,&size,&dir);
 if(!rc)return dir?0:HLE_ST_IO;
 if(rc!=HLE_ST_MISSING)return rc;
 return s->fs.mkdir(s->fs.ctx,p)?HLE_ST_IO:0;
}
static int ensure_root(HleCsStore*s){
 char path[CS_PATH];int rc=join(path,sizeof path,s->root,"checkpoints");if(rc)return rc;
 for(size_t i=1;path[i];i++)if(path[i]=='/'&&path[i-1]!=':'){
  char c=path[i];path[i]=0;rc=mkdir_one(s,path);path[i]=c;if(rc)return rc;
 }
 return mkdir_one(s,path);
}
static int64_t file_read(void*v,uint32_t off,void*p,uint32_t n){
 HleCsFile*f=v;HleCsFs*fs=&f->store->fs;
 if(!f->handle||off>f->size||n>f->size-off||fs->seek(fs->ctx,f->handle,off))return-1;
 return fs->read(fs->ctx,f->handle,p,n);
}
static int64_t file_write(void*v,uint32_t off,const void*p,uint32_t n){
 HleCsFile*f=v;HleCsFs*fs=&f->store->fs;
 if(!f->handle||off>HLE_ST_MAX_BYTES||n>HLE_ST_MAX_BYTES-off||fs->seek(fs->ctx,f->handle,off))return-1;
 int64_t r=fs->write(fs->ctx,f->handle,p,n);
 if(r==(int64_t)n&&off+n>f->size)f->size=off+n;return r;
}
int hle_cs_file_open(HleCsStore*s,HleCsFile*f,const char*p,int writing){
 if(!s||!f||!path_shape(p)||(writing&&!writable_path(p)))return HLE_ST_FORMAT;
 memset(f,0,sizeof*f);f->store=s;
 size_t len=bounded(p,sizeof f->path);if(len>=sizeof f->path)return HLE_ST_LIMIT;memcpy(f->path,p,len+1);
 if(!writing){int dir;int rc=s->fs.stat(s->fs.ctx,p,&f->size,&dir);if(rc)return rc;if(dir)return HLE_ST_FORMAT;}
 f->handle=s->fs.open(s->fs.ctx,p,writing?"w+b":"rb");if(!f->handle)return HLE_ST_IO;
 f->io=(HleStIO){f,file_read,writing?file_write:NULL};return 0;
}
int hle_cs_file_close(HleCsFile*f,int flush){
 if(!f||!f->handle)return HLE_ST_FORMAT;
 HleCsFs*fs=&f->store->fs;int rc=0;
 if(flush&&fs->flush(fs->ctx,f->handle))rc=HLE_ST_IO;
 if(fs->close(fs->ctx,f->handle))rc=HLE_ST_IO;
 f->handle=NULL;return rc;
}
static uint16_t get16(const unsigned char*p){return(uint16_t)(p[0]|(uint16_t)p[1]<<8);}
static uint32_t get32(const unsigned char*p){return(uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;}
static int header_count(HleCsFile*f,uint32_t*count){
 unsigned char h[48];if(f->size<48||f->size>HLE_ST_MAX_BYTES)return HLE_ST_FORMAT;
 if(f->io.read(f->io.ctx,0,h,48)!=48)return HLE_ST_IO;
 uint32_t c=get32(h+40);memset(h+40,0,4);
 uint32_t gid=get16(h+24),n=get16(h+26),body=get32(h+28);
 if(memcmp(h,"P2RCSAVE",8)||get32(h+8)!=1||(get32(h+12)&~1u)||get32(h+44)||hle_st_crc32(h,48)!=c||
    !gid||gid>=64||!n||n>HLE_ST_MAX_ENTRIES||body!=f->size-48||body<gid+48u*n||get32(h+32)>HLE_ST_MAX_PAYLOAD)return HLE_ST_FORMAT;
 *count=n;return 0;
}
int hle_cs_header_capacity(HleCsStore*s,int slot,uint32_t*count){
 if(!s||!count)return HLE_ST_FORMAT;*count=0;char p[CS_PATH];int rc=slot_path(s,slot,p,sizeof p);if(rc)return rc;
 HleCsFile f;rc=hle_cs_file_open(s,&f,p,0);if(rc)return rc;
 rc=header_count(&f,count);if(hle_cs_file_close(&f,0))return HLE_ST_IO;return rc;
}
static int read_path(HleCsStore*s,const char*p,const char*id,HleStEntry*e,uint32_t cap,HleStSummary*sum,void*scratch,uint32_t n){
 HleCsFile f;int rc=hle_cs_file_open(s,&f,p,0);if(rc)return rc;
 uint32_t count;rc=header_count(&f,&count);
 if(!rc&&count>cap)rc=HLE_ST_LIMIT;
 if(!rc)rc=hle_st_decode(&f.io,f.size,id,e,cap,sum,scratch,n);
 if(hle_cs_file_close(&f,0))return HLE_ST_IO;return rc;
}
int hle_cs_read(HleCsStore*s,int slot,const char*id,HleStEntry*e,uint32_t cap,HleStSummary*sum,void*scratch,uint32_t n){
 if(!s||!sum)return HLE_ST_FORMAT;memset(sum,0,sizeof*sum);char p[CS_PATH];int rc=slot_path(s,slot,p,sizeof p);
 return rc?rc:read_path(s,p,id,e,cap,sum,scratch,n);
}
static int compare_paths(HleCsStore*s,const char*a,const char*b,void*scratch,uint32_t n){
 HleCsFile x,y;int rc=hle_cs_file_open(s,&x,a,0);if(rc)return rc;
 rc=hle_cs_file_open(s,&y,b,0);if(rc){hle_cs_file_close(&x,0);return rc;}
 rc=hle_st_compare(&x.io,x.size,&y.io,y.size,scratch,n);
 int cx=hle_cs_file_close(&x,0),cy=hle_cs_file_close(&y,0);if(cx||cy)return HLE_ST_IO;return rc;
}
int hle_cs_scan(HleCsStore*s,const char*id,HleStEntry*e,uint32_t cap,HleCsChoice*c,void*scratch,uint32_t n){
 if(!s||!id||!e||!c||!scratch||n<512)return HLE_ST_FORMAT;
 memset(c,0,sizeof*c);c->selected=-1;
 for(int i=0;i<2;i++)c->status[i]=hle_cs_read(s,i,id,e,cap,&c->summary[i],scratch,n);
 for(int i=0;i<2;i++)if(c->status[i]==HLE_ST_IO||c->status[i]==HLE_ST_IDENTITY||c->status[i]==HLE_ST_LIMIT)return c->status[i];
 int a=c->status[0]==0,b=c->status[1]==0;
 if(!a&&!b){if(c->status[0]==HLE_ST_MISSING&&c->status[1]==HLE_ST_MISSING)return HLE_ST_MISSING;return HLE_ST_FORMAT;}
 int eq=0;
 if(a&&b&&c->summary[0].generation==c->summary[1].generation){
  char pa[CS_PATH],pb[CS_PATH];int rc=slot_path(s,0,pa,sizeof pa);if(rc)return rc;rc=slot_path(s,1,pb,sizeof pb);if(rc)return rc;
  eq=compare_paths(s,pa,pb,scratch,n);if(eq<0)return eq;
 }
 int selected=hle_st_select(a?&c->summary[0]:NULL,b?&c->summary[1]:NULL,eq==1);if(selected<0)return selected;
 HleStSummary latest;int rc=hle_cs_read(s,selected,id,e,cap,&latest,scratch,n);if(rc)return rc;
 HleStSummary*old=&c->summary[selected];
 if(latest.generation!=old->generation||latest.body_crc!=old->body_crc||latest.total_bytes!=old->total_bytes)return HLE_ST_CONFLICT;
 c->selected=selected;return 0;
}
static int same_summary(const HleStSummary*a,const HleStSummary*b){
 return a->generation==b->generation&&a->count==b->count&&a->formatted==b->formatted&&
        a->total_bytes==b->total_bytes&&a->body_crc==b->body_crc&&a->payload_bytes==b->payload_bytes&&!strcmp(a->game_id,b->game_id);
}
static int path_equal(const char*a,const char*b){
 for(;;){
  while(a[0]=='/'&&a[1]=='/')a++;while(b[0]=='/'&&b[1]=='/')b++;
  unsigned char x=(unsigned char)*a,y=(unsigned char)*b;
  if(x>='A'&&x<='Z')x=(unsigned char)(x+32);if(y>='A'&&y<='Z')y=(unsigned char)(y+32);
  if(x!=y)return 0;if(!x)return 1;a++;b++;
 }
}
static int source_alias(HleCsStore*s,const HleStIO*source){
 if(source->read!=file_read)return 0;
 const HleCsFile*input=source->ctx;if(!input)return 1;
 static const char*names[]={"checkpoints/CARD.NEW","checkpoints/CARD1A.BIN.new","checkpoints/CARD1B.BIN.new"};
 char path[CS_PATH];for(unsigned i=0;i<3;i++){
  if(join(path,sizeof path,s->root,names[i]))return 1;
  if(path_equal(input->path,path))return 1;
 }
 return 0;
}
static int archive_invalid(HleCsStore*s,const char*path,uint64_t generation){
 char dest[CS_PATH];
 for(unsigned i=0;i<100;i++){
  int n=snprintf(dest,sizeof dest,"%s.bad.%016llx.%u",path,(unsigned long long)generation,i);
  if(n<0||(size_t)n>=sizeof dest)return HLE_ST_LIMIT;
  uint32_t size;int dir;int rc=s->fs.stat(s->fs.ctx,dest,&size,&dir);
  if(rc==HLE_ST_MISSING)return s->fs.rename(s->fs.ctx,path,dest)?HLE_ST_IO:0;
  if(rc)return rc;
 }
 return HLE_ST_IO;
}
static int commit_candidate(HleCsStore*s,const char*id,const char*candidate,const HleStSummary*expected,int importing,
                            HleStEntry*e,uint32_t cap,HleCsChoice*c,void*scratch,uint32_t n){
 HleStSummary verified;int rc=read_path(s,candidate,id,e,cap,&verified,scratch,n);if(rc)return rc;
 if(!same_summary(&verified,expected))return HLE_ST_CONFLICT;
 rc=hle_cs_scan(s,id,e,cap,c,scratch,n);
 if(rc!=0&&rc!=HLE_ST_MISSING&&!(importing&&rc==HLE_ST_FORMAT))return rc;
 int selected=c->selected;
 if(selected>=0){
  uint64_t old=c->summary[selected].generation;
  if(expected->generation<old)return importing?0:HLE_ST_GENERATION;
  if(expected->generation==old){
   char current[CS_PATH];rc=slot_path(s,selected,current,sizeof current);if(rc)return rc;
   int eq=compare_paths(s,candidate,current,scratch,n);if(eq<0)return eq;
   return eq==1?0:HLE_ST_CONFLICT;
  }
  if(!importing){uint64_t next;if(hle_st_next_generation(old,&next)||next!=expected->generation)return HLE_ST_GENERATION;}
 }else if(!importing&&expected->generation!=1)return HLE_ST_GENERATION;
 int target=selected==0?1:0;
 char final[CS_PATH],incoming[CS_PATH];rc=slot_path(s,target,final,sizeof final);if(rc)return rc;
 int ln=snprintf(incoming,sizeof incoming,"%s.new",final);if(ln<0||(size_t)ln>=sizeof incoming)return HLE_ST_LIMIT;
 uint32_t old_size;int old_dir;int existing=s->fs.stat(s->fs.ctx,incoming,&old_size,&old_dir);
 if(!existing){if(old_dir)return HLE_ST_FORMAT;rc=archive_invalid(s,incoming,expected->generation);if(rc)return rc;}
 else if(existing!=HLE_ST_MISSING)return existing;
 if(s->fs.rename(s->fs.ctx,candidate,incoming))return HLE_ST_IO;
 rc=read_path(s,incoming,id,e,cap,&verified,scratch,n);if(rc)return rc;
 if(!same_summary(&verified,expected))return HLE_ST_CONFLICT;
 if(c->status[target]!=HLE_ST_MISSING){
  /* FAT cannot replace an existing destination. Only the verified inactive
   * older generation is replaceable; selected and verified incoming stay live. */
  if(c->status[target]==0&&selected>=0&&s->fs.remove){if(s->fs.remove(s->fs.ctx,final))return HLE_ST_IO;}
  else {rc=archive_invalid(s,final,expected->generation);if(rc)return rc;}
 }
 if(s->fs.rename(s->fs.ctx,incoming,final))return HLE_ST_IO;
 c->status[target]=0;c->summary[target]=verified;c->selected=target;return 0;
}
int hle_cs_publish(HleCsStore*s,const char*id,uint64_t generation,int formatted,HleStEntry*e,uint32_t count,uint32_t cap,
                   HleStReadData reader,void*ctx,HleCsChoice*c,void*scratch,uint32_t n){
 if(!s||!id||!e||!c||!scratch||n<512||!count||count>cap||cap>HLE_ST_MAX_ENTRIES)return HLE_ST_FORMAT;
 int rc=ensure_root(s);if(rc)return rc;char candidate[CS_PATH];rc=join(candidate,sizeof candidate,s->root,"checkpoints/CARD.NEW");if(rc)return rc;
 HleCsFile f;rc=hle_cs_file_open(s,&f,candidate,1);if(rc)return rc;
 uint32_t bytes=0;rc=hle_st_encode(&f.io,id,generation,formatted,e,count,reader,ctx,scratch,n,&bytes);
 int close=hle_cs_file_close(&f,1);if(rc)return rc;if(close)return close;
 HleStSummary sum;rc=read_path(s,candidate,id,e,cap,&sum,scratch,n);if(rc)return rc;
 return commit_candidate(s,id,candidate,&sum,0,e,cap,c,scratch,n);
}
int hle_cs_import(HleCsStore*s,const HleStIO*source,uint32_t size,const char*id,HleStEntry*e,uint32_t cap,HleCsChoice*c,void*scratch,uint32_t n){
 if(!s||!source||!source->read||!id||!e||!c||!scratch||n<512||cap>HLE_ST_MAX_ENTRIES)return HLE_ST_FORMAT;
 if(source_alias(s,source))return HLE_ST_FORMAT;
 HleStSummary sum;int rc=hle_st_decode(source,size,id,e,cap,&sum,scratch,n);if(rc)return rc;
 rc=ensure_root(s);if(rc)return rc;char candidate[CS_PATH];rc=join(candidate,sizeof candidate,s->root,"checkpoints/CARD.NEW");if(rc)return rc;
 HleCsFile f;rc=hle_cs_file_open(s,&f,candidate,1);if(rc)return rc;
 for(uint32_t off=0;off<size;){uint32_t take=size-off;if(take>n)take=n;
  if(source->read(source->ctx,off,scratch,take)!=(int64_t)take||f.io.write(f.io.ctx,off,scratch,take)!=(int64_t)take){rc=HLE_ST_IO;break;}off+=take;}
 int close=hle_cs_file_close(&f,1);if(rc)return rc;if(close)return close;
 return commit_candidate(s,id,candidate,&sum,1,e,cap,c,scratch,n);
}
static unsigned depth(const char*p){unsigned n=*p?1:0;for(;*p;p++)if(*p=='/')n++;return n;}
int hle_cs_restore(HleCsStore*s,int slot,const char*id,const char*root,HleStEntry*e,uint32_t cap,HleStSummary*sum,void*scratch,uint32_t n){
 if(!s||!id||!root||!writable_path(root)||!e||!sum||!scratch||n<512)return HLE_ST_FORMAT;
 char source_path[CS_PATH],path[CS_PATH];int rc=slot_path(s,slot,source_path,sizeof source_path);if(rc)return rc;
 HleCsFile source;rc=hle_cs_file_open(s,&source,source_path,0);if(rc)return rc;
 uint32_t records;rc=header_count(&source,&records);if(!rc&&records>cap)rc=HLE_ST_LIMIT;
 if(!rc)rc=hle_st_decode(&source.io,source.size,id,e,cap,sum,scratch,n);
 if(rc){hle_cs_file_close(&source,0);return rc;}
 uint32_t sz;int dir;rc=s->fs.stat(s->fs.ctx,root,&sz,&dir);
 if(rc!=HLE_ST_MISSING){hle_cs_file_close(&source,0);return rc?rc:HLE_ST_FORMAT;}
 if(s->fs.mkdir(s->fs.ctx,root)){hle_cs_file_close(&source,0);return HLE_ST_IO;}
 rc=0;
 unsigned max_depth=0;for(uint32_t i=1;i<sum->count;i++){unsigned d=depth(e[i].path);if(d>max_depth)max_depth=d;}
 for(unsigned d=1;d<=max_depth&&!rc;d++)for(uint32_t i=1;i<sum->count;i++)if(e[i].is_dir&&depth(e[i].path)==d){
  rc=join(path,sizeof path,root,e[i].path);if(!rc&&s->fs.mkdir(s->fs.ctx,path))rc=HLE_ST_IO;if(rc)break;
 }
 for(uint32_t i=1;i<sum->count&&!rc;i++)if(!e[i].is_dir){
  rc=join(path,sizeof path,root,e[i].path);if(rc)break;
  int exists=s->fs.stat(s->fs.ctx,path,&sz,&dir);if(exists!=HLE_ST_MISSING){rc=exists?exists:HLE_ST_FORMAT;break;}
  HleCsFile out;rc=hle_cs_file_open(s,&out,path,1);if(rc)break;
  for(uint32_t off=0;off<e[i].size;){uint32_t take=e[i].size-off;if(take>n)take=n;
   if(source.io.read(source.io.ctx,e[i].payload_offset+off,scratch,take)!=(int64_t)take||out.io.write(out.io.ctx,off,scratch,take)!=(int64_t)take){rc=HLE_ST_IO;break;}off+=take;}
  int close=hle_cs_file_close(&out,1);if(!rc&&close)rc=close;if(rc)break;
  rc=hle_cs_file_open(s,&out,path,0);if(rc)break;
  if(out.size!=e[i].size)rc=HLE_ST_FORMAT;
  unsigned char*a=scratch,*b=a+n/2;
  for(uint32_t off=0;off<e[i].size&&!rc;){uint32_t take=e[i].size-off;if(take>n/2)take=n/2;
   if(source.io.read(source.io.ctx,e[i].payload_offset+off,a,take)!=(int64_t)take||out.io.read(out.io.ctx,off,b,take)!=(int64_t)take)rc=HLE_ST_IO;
   else if(memcmp(a,b,take))rc=HLE_ST_FORMAT;off+=take;}
  close=hle_cs_file_close(&out,0);if(!rc&&close)rc=close;
 }
 int close=hle_cs_file_close(&source,0);if(!rc&&close)rc=close;return rc;
}

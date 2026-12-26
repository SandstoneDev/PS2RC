#include "hle_card_store.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static unsigned rename_calls,directory_syncs;
int __real_rename(const char*,const char*);
int __real_fsync(int);
int __wrap_rename(const char*a,const char*b){int rc=__real_rename(a,b);if(!rc)rename_calls++;return rc;}
int __wrap_fsync(int fd){struct stat s;if(fstat(fd,&s)==0&&S_ISDIR(s.st_mode))directory_syncs++;return __real_fsync(fd);}

static unsigned seed=3;
static int64_t payload(void*v,const char*p,uint32_t off,void*out,uint32_t n){(void)v;(void)p;for(uint32_t i=0;i<n;i++)((unsigned char*)out)[i]=(unsigned char)(seed+off+i);return n;}
static void fill(HleStEntry*e){memset(e,0,3*sizeof*e);e[0].is_dir=1;e[0].mode=0x8427;e[0].dir_slots=4;
 strcpy(e[1].path,"Card1/\x82\xa0");e[1].size=4097;e[1].mode=0x8497;e[1].order=9;e[1].mtime=(HleStDate){59,58,23,31,12,2026};
 strcpy(e[2].path,"Card1");e[2].is_dir=1;e[2].mode=0x8427;e[2].order=7;e[2].dir_slots=3;e[2].deleted_slots=1;}
static void path(char*out,size_t cap,const char*a,const char*b){int n=snprintf(out,cap,"%s/%s",a,b);assert(n>0&&(size_t)n<cap);}
static uint32_t digest(const char*p){FILE*f=fopen(p,"rb");assert(f);unsigned char b[1024];uint32_t c=0;size_t n;while((n=fread(b,1,sizeof b,f)))for(size_t i=0;i<n;i++)c=c*33+b[i];assert(!ferror(f));assert(fclose(f)==0);return c;}
static int fat_rename(void*c,const char*a,const char*b){(void)c;const HleCsFs*fs=hle_cs_default_fs();uint32_t n;int dir;if(fs->stat(fs->ctx,b,&n,&dir)!=HLE_ST_MISSING)return HLE_ST_IO;return fs->rename(fs->ctx,a,b);}
enum {F_OPEN,F_READ,F_WRITE,F_SEEK,F_FLUSH,F_CLOSE,F_STAT,F_MKDIR,F_RENAME,F_REMOVE,F_COUNT};
typedef struct{unsigned count[F_COUNT],kind,nth,hit,enabled;} Fault;
static int fault(Fault*f,unsigned k){f->count[k]++;if(f->enabled&&f->kind==k&&f->nth==f->count[k]){f->hit=1;return 1;}return 0;}
static void*fo(void*c,const char*p,const char*m){Fault*f=c;if(fault(f,F_OPEN))return NULL;return hle_cs_default_fs()->open(NULL,p,m);}
static int64_t fr(void*c,void*h,void*p,uint32_t n){Fault*f=c;if(fault(f,F_READ))return n?(int64_t)n-1:-1;return hle_cs_default_fs()->read(NULL,h,p,n);}
static int64_t fw(void*c,void*h,const void*p,uint32_t n){Fault*f=c;if(fault(f,F_WRITE)){if(n)hle_cs_default_fs()->write(NULL,h,p,n-1);return n?(int64_t)n-1:-1;}return hle_cs_default_fs()->write(NULL,h,p,n);}
static int fk(void*c,void*h,uint32_t n){Fault*f=c;if(fault(f,F_SEEK))return HLE_ST_IO;return hle_cs_default_fs()->seek(NULL,h,n);}
static int ff(void*c,void*h){Fault*f=c;if(fault(f,F_FLUSH))return HLE_ST_IO;return hle_cs_default_fs()->flush(NULL,h);}
static int fc(void*c,void*h){Fault*f=c;int fail=fault(f,F_CLOSE);int rc=hle_cs_default_fs()->close(NULL,h);return fail?HLE_ST_IO:rc;}
static int ft(void*c,const char*p,uint32_t*n,int*d){Fault*f=c;if(fault(f,F_STAT))return HLE_ST_IO;return hle_cs_default_fs()->stat(NULL,p,n,d);}
static int fm(void*c,const char*p){Fault*f=c;if(fault(f,F_MKDIR))return HLE_ST_IO;return hle_cs_default_fs()->mkdir(NULL,p);}
static int fn(void*c,const char*a,const char*b){Fault*f=c;if(fault(f,F_RENAME))return HLE_ST_IO;return fat_rename(NULL,a,b);}
static int fu(void*c,const char*p){Fault*f=c;if(fault(f,F_REMOVE))return HLE_ST_IO;return hle_cs_default_fs()->remove(NULL,p);}
static void corruption(const char*p){FILE*f=fopen(p,"r+b");assert(f);assert(fseek(f,-1,SEEK_END)==0);int v=fgetc(f);assert(v>=0);assert(fseek(f,-1,SEEK_END)==0);assert(fputc(v^1,f)>=0);assert(fclose(f)==0);}
static void fault_matrix(const char*base,HleStEntry*e,unsigned char*scratch){
 unsigned exercised=0;
 for(unsigned kind=0;kind<F_COUNT;kind++)for(unsigned nth=1;nth<=3;nth++){
  Fault f={0};HleCsFs fs={&f,fo,fr,fw,fk,ff,fc,ft,fm,fn,fu};char root[1024],label[32],bpath[1200];
  snprintf(label,sizeof label,"fault_%u_%u",kind,nth);path(root,sizeof root,base,label);HleCsStore st;HleCsChoice c;
  assert(hle_cs_init(&st,root,&fs)==0);seed=3;fill(e);assert(hle_cs_publish(&st,"OWNED",1,1,e,3,3,payload,NULL,&c,scratch,1024)==0);
  seed=4;fill(e);assert(hle_cs_publish(&st,"OWNED",2,1,e,3,3,payload,NULL,&c,scratch,1024)==0);
  path(bpath,sizeof bpath,root,"checkpoints/CARD1B.BIN");uint32_t previous=digest(bpath);
  memset(f.count,0,sizeof f.count);f.kind=kind;f.nth=nth;f.enabled=1;seed=5;fill(e);
  int rc=hle_cs_publish(&st,"OWNED",3,1,e,3,3,payload,NULL,&c,scratch,1024);
  f.enabled=0;if(f.hit){assert(rc<0);exercised++;}else assert(rc==0);
  assert(digest(bpath)==previous);assert(hle_cs_scan(&st,"OWNED",e,3,&c,scratch,1024)==0);
  /* A failed final rename leaves a verified .new; retry must work with FAT's
     no-overwrite rule and retain that candidate in an owned archive. */
  if(kind==F_RENAME&&nth==2&&f.hit){seed=5;fill(e);assert(hle_cs_publish(&st,"OWNED",3,1,e,3,3,payload,NULL,&c,scratch,1024)==0);}
 }
 printf("STORE_FAULTS_PASS actual_failures=%u cases30 selected_bytes_unchanged FAT_retry\n",exercised);
}
int main(int argc,char**argv){assert(argc==2);char root[1024],file[1200],restore[1200],copy[1200];path(root,sizeof root,argv[1],"primary");
 HleCsStore st;HleCsChoice c;HleStSummary s;HleStEntry*e=calloc(512,sizeof*e);assert(e);unsigned char scratch[1024];
 HleCsFs fat=*hle_cs_default_fs();fat.rename=fat_rename;
 assert(hle_cs_init(&st,root,&fat)==0);assert(hle_cs_scan(&st,"OWNED",e,512,&c,scratch,sizeof scratch)==HLE_ST_MISSING&&c.selected==-1);
 fill(e);assert(hle_cs_publish(&st,"OWNED",1,1,e,3,512,payload,NULL,&c,scratch,sizeof scratch)==0&&c.selected==0&&c.summary[0].generation==1);
 assert(rename_calls>0&&directory_syncs>=rename_calls);
 path(file,sizeof file,root,"checkpoints/CARD1A.BIN");uint32_t old_a=digest(file);
 seed=7;fill(e);assert(hle_cs_publish(&st,"OWNED",2,1,e,3,512,payload,NULL,&c,scratch,sizeof scratch)==0&&c.selected==1);assert(digest(file)==old_a);
 path(file,sizeof file,root,"checkpoints/CARD1B.BIN");uint32_t old_b=digest(file);
 seed=8;fill(e);assert(hle_cs_publish(&st,"OWNED",2,1,e,3,512,payload,NULL,&c,scratch,sizeof scratch)==HLE_ST_CONFLICT);assert(digest(file)==old_b);
 seed=9;fill(e);assert(hle_cs_publish(&st,"OWNED",3,1,e,3,512,payload,NULL,&c,scratch,sizeof scratch)==0&&c.selected==0);assert(digest(file)==old_b);
 path(file,sizeof file,root,"checkpoints/CARD1A.BIN");FILE*f=fopen(file,"r+b");assert(f);assert(fseek(f,-1,SEEK_END)==0);int v=fgetc(f);assert(v>=0);assert(fseek(f,-1,SEEK_END)==0);assert(fputc(v^1,f)>=0);assert(fclose(f)==0);
 assert(hle_cs_scan(&st,"OWNED",e,512,&c,scratch,sizeof scratch)==0&&c.selected==1&&c.status[0]==HLE_ST_FORMAT&&c.summary[1].generation==2);
 assert(hle_cs_scan(&st,"OTHER",e,512,&c,scratch,sizeof scratch)==HLE_ST_IDENTITY);
 path(restore,sizeof restore,argv[1],"restored");assert(hle_cs_restore(&st,1,"OWNED",restore,e,512,&s,scratch,sizeof scratch)==0&&s.generation==2);
 path(file,sizeof file,restore,"Card1/\x82\xa0");f=fopen(file,"rb");assert(f);for(unsigned i=0;i<4097;i++)assert(fgetc(f)==(int)(unsigned char)(7+i));assert(fgetc(f)==EOF&&fclose(f)==0);
 uint32_t restored=digest(file);assert(hle_cs_restore(&st,1,"OWNED",restore,e,512,&s,scratch,sizeof scratch)<0&&digest(file)==restored);
 path(copy,sizeof copy,argv[1],"imported");HleCsStore other;assert(hle_cs_init(&other,copy,NULL)==0);
 path(file,sizeof file,root,"checkpoints/CARD1B.BIN");HleCsFile source;assert(hle_cs_file_open(&st,&source,file,0)==0);uint32_t source_hash=digest(file);
 assert(hle_cs_import(&other,&source.io,source.size,"OWNED",e,512,&c,scratch,sizeof scratch)==0&&c.summary[c.selected].generation==2);
 assert(hle_cs_file_close(&source,0)==0&&digest(file)==source_hash);
 assert(hle_cs_scan(&other,"OWNED",e,512,&c,scratch,sizeof scratch)==0);
 uint32_t count=0;assert(hle_cs_header_capacity(&other,c.selected,&count)==0&&count==3);
 assert(hle_cs_scan(&other,"OWNED",e,2,&c,scratch,sizeof scratch)==HLE_ST_LIMIT);
 /* Fully invalid local slots cannot mean a new blank card. Valid native input
    may recover, retaining the replaced corrupt source and other corrupt slot. */
 path(file,sizeof file,root,"checkpoints/CARD1B.BIN");corruption(file);uint32_t corrupt_b=digest(file);
 assert(hle_cs_scan(&st,"OWNED",e,512,&c,scratch,sizeof scratch)==HLE_ST_FORMAT);
 char native_path[1200];path(native_path,sizeof native_path,copy,"checkpoints/CARD1A.BIN");assert(hle_cs_file_open(&other,&source,native_path,0)==0);
 assert(hle_cs_import(&st,&source.io,source.size,"OWNED",e,512,&c,scratch,sizeof scratch)==0&&c.selected==0&&c.summary[0].generation==2);
 assert(hle_cs_file_close(&source,0)==0&&digest(file)==corrupt_b);
 char archive[1200];path(archive,sizeof archive,root,"checkpoints/CARD1A.BIN.bad.0000000000000002.0");assert(access(archive,F_OK)==0);
 /* A retained idempotent candidate is a valid container, but it cannot be an
    import source when publication owns that same candidate pathname. */
 seed=7;fill(e);assert(hle_cs_publish(&st,"OWNED",2,1,e,3,512,payload,NULL,&c,scratch,sizeof scratch)==0);
 path(file,sizeof file,root,"checkpoints/CARD.NEW");source_hash=digest(file);assert(hle_cs_file_open(&st,&source,file,0)==0);
 assert(hle_cs_import(&st,&source.io,source.size,"OWNED",e,512,&c,scratch,sizeof scratch)==HLE_ST_FORMAT);
 assert(hle_cs_file_close(&source,0)==0&&digest(file)==source_hash);
 fault_matrix(argv[1],e,scratch);
 free(e);puts("STORE_PASS generations/fallback/conflict/import/true_missing/raw_names/arbitrary_parent_order/restore/source_immutable");return 0;}

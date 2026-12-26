/* Package files are immutable. All new writable state is outside disc0 and the EBOOT folder. */
#include <pspkernel.h>
#include <pspiofilemgr.h>
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include "hle_paths_psp.h"
static HleBundle bundle;
static SceUID map_uid=-1;
static int copy_path(char*out,size_t n,const char*p){int k=snprintf(out,n,"%s",p);return k<0||(size_t)k>=n?-1:0;}
static int mkdirs(const char*p){char s[512];if(copy_path(s,sizeof s,p)<0)return -1;for(char*q=s+5;*q;q++)if(*q=='/'){*q=0;SceIoStat st;int r=sceIoGetstat(s,&st);if(r<0){if((unsigned)r!=0x80010002u||sceIoMkdir(s,0777)<0)return -1;}else if(!FIO_S_ISDIR(st.st_mode))return -1;*q='/';}return 0;}
static int read_file(const char*p,void*b,unsigned cap,unsigned*n){
 SceUID f=sceIoOpen(p,PSP_O_RDONLY,0);if(f<0)return f;
 SceOff sz=sceIoLseek(f,0,PSP_SEEK_END);int rc=-1;
 if(sz>=0&&sz<=cap&&sceIoLseek(f,0,PSP_SEEK_SET)==0&&sceIoRead(f,b,(unsigned)sz)==sz){*n=(unsigned)sz;rc=0;}
 if(sceIoClose(f)<0)rc=-1;return rc;
}
int hle_paths_init(const char*executable){
 HleBundle initial;if(hle_bundle_init(&initial,executable,0,0,0,0)<0){memset(&initial,0,sizeof initial);strcpy(initial.assets,"disc0:/PSP_GAME/USRDIR/");initial.iso=1;}
 char p[512],d[4096];unsigned dn=0,mn=0;const void*map=0;
 if(snprintf(p,sizeof p,"%sBOOT.CFG",initial.assets)>=(int)sizeof p)return -1;
 int r=read_file(p,d,sizeof d,&dn);
 if(r<0&&((unsigned)r!=0x80010002u||initial.iso))return -1;
 if(r<0)return hle_bundle_init(&bundle,executable,0,0,0,0);
 snprintf(p,sizeof p,"%sPATHMAP.BIN",initial.assets);SceIoStat st;
 r=sceIoGetstat(p,&st);
 if(r>=0){if(st.st_size<20||st.st_size>262144)return -1;map_uid=sceKernelAllocPartitionMemory(2,"ps2rc_pathmap",PSP_SMEM_High,(unsigned)st.st_size,0);if(map_uid<0)return -1;
  map=sceKernelGetBlockHeadAddr(map_uid);if(read_file(p,(void*)map,(unsigned)st.st_size,&mn)<0)return -1;
 }else if(initial.iso||(unsigned)r!=0x80010002u)return -1;
 if(hle_bundle_init(&bundle,executable,d,dn,map,mn)<0)return -1;
 snprintf(p,sizeof p,"%smodules/",bundle.state);if(mkdirs(p)<0)return -1;
 return 0;
}
const HleBundle*hle_paths_bundle(void){return &bundle;}
const char*hle_paths_write_root(void){return bundle.enabled?bundle.state:bundle.assets;}
const char*hle_paths_asset_root(void){return bundle.assets;}
int hle_paths_asset(const char*l,char*out,size_t n){return hle_bundle_asset(&bundle,l,out,n);}
int hle_paths_resolve_read(const char*p,char*out,size_t n){
 size_t len=strlen(bundle.assets);if(bundle.enabled&&!strncmp(p,bundle.assets,len))return hle_paths_asset(p+len,out,n);
 return copy_path(out,n,p);
}
int hle_paths_module(const char*name,char*out,size_t n){
 if(!bundle.enabled){int k=snprintf(out,n,"%s%s",bundle.assets,name);return k<0||(size_t)k>=n?-1:0;}
 char src[512],dest[512],tmp[512];if(strchr(name,'/')||strchr(name,':')||strchr(name,'\\')||hle_paths_asset(name,src,sizeof src)<0)return -1;
 if(snprintf(dest,sizeof dest,"%smodules/%s",bundle.state,name)>=(int)sizeof dest||snprintf(tmp,sizeof tmp,"%s.new",dest)>=(int)sizeof tmp)return -1;
 SceUID in=sceIoOpen(src,PSP_O_RDONLY,0);if(in<0)return -1;SceUID f=sceIoOpen(tmp,PSP_O_WRONLY|PSP_O_CREAT|PSP_O_TRUNC,0777);int rc=f<0?-1:0;unsigned char b[4096];
 while(!rc){int k=sceIoRead(in,b,sizeof b);if(k<0){rc=-1;break;}if(!k)break;if(sceIoWrite(f,b,k)!=k)rc=-1;}
 if(sceIoClose(in)<0)rc=-1;if(f>=0&&sceIoClose(f)<0)rc=-1;if(rc)return rc;
 /* Verify exact bytes before exposing a module. Existing cache is never trusted. */
 in=sceIoOpen(src,PSP_O_RDONLY,0);f=sceIoOpen(tmp,PSP_O_RDONLY,0);if(in<0||f<0)rc=-1;
 while(!rc){unsigned char c[4096];int k=sceIoRead(in,b,sizeof b),j=sceIoRead(f,c,sizeof c);if(k<0||j!=k||(k&&memcmp(b,c,k))){rc=-1;break;}if(!k)break;}
 if(in>=0&&sceIoClose(in)<0)rc=-1;if(f>=0&&sceIoClose(f)<0)rc=-1;if(rc)return rc;
 SceIoStat st;int exists=sceIoGetstat(dest,&st);if(exists>=0){if(sceIoRemove(dest)<0)return -1;}else if((unsigned)exists!=0x80010002u)return -1;
 if(sceIoRename(tmp,dest)<0)return -1;return copy_path(out,n,dest);
}

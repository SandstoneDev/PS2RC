#include "hle_bundle.h"
#include "hle_save_tree.h"
#include <string.h>
#include <stdio.h>

static unsigned u16(const unsigned char*p){return p[0]|((unsigned)p[1]<<8);}
static uint32_t u32(const unsigned char*p){return u16(p)|(uint32_t)u16(p+2)<<16;}
static int hex(int c){if(c>='0'&&c<='9')return c-'0';if(c>='a'&&c<='f')return c-'a'+10;if(c>='A'&&c<='F')return c-'A'+10;return -1;}
/* Unicode scalar values only: reject overlong encodings, surrogate codepoints,
 * truncated sequences and values beyond U+10FFFF. No normalization changes the
 * original logical spelling stored by the converter. */
static int utf8(const unsigned char*p,size_t n){
 for(size_t i=0;i<n;){unsigned c=p[i++],need,min=0x80,max=0xbf;
  if(c<0x80)continue;
  if(c>=0xc2&&c<=0xdf)need=1;
  else if(c>=0xe0&&c<=0xef){need=2;if(c==0xe0)min=0xa0;if(c==0xed)max=0x9f;}
  else if(c>=0xf0&&c<=0xf4){need=3;if(c==0xf0)min=0x90;if(c==0xf4)max=0x8f;}
  else return 0;
  if(need>n-i||p[i]<min||p[i]>max)return 0;i++;
  while(--need){if(p[i]<0x80||p[i]>0xbf)return 0;i++;}
 }return 1;
}
static int disc_device(const char*p){
 static const char name[]="disc0:";
 for(unsigned i=0;i<sizeof name-1;i++){unsigned c=(unsigned char)p[i];if(!c)return 0;if(c>='A'&&c<='Z')c+=32;if(c!=(unsigned char)name[i])return 0;}
 return 1;
}
static int decode(char*out,size_t cap,const char*p,size_t n){
 size_t w=0;for(size_t i=0;i<n;i++){
  unsigned c=(unsigned char)p[i];
  if(c=='%'){if(i+2>=n||hex(p[i+1])<0||hex(p[i+2])<0)return -1;c=(unsigned)(hex(p[i+1])*16+hex(p[i+2]));i+=2;}
  if(!c||c<32||c==127||w+1>=cap)return -1;out[w++]=(char)c;
 }out[w]=0;return utf8((const unsigned char*)out,w)?0:-1;
}
static int relative(const char*p){
 if(!p||!*p||*p=='/')return 0;
 for(const char*q=p;;){const char*end=strchr(q,'/');size_t n=end?(size_t)(end-q):strlen(q);
  if(!n||(n==1&&q[0]=='.')||(n==2&&q[0]=='.'&&q[1]=='.'))return 0;
  for(size_t j=0;j<n;j++)if(q[j]==':'||q[j]=='\\'||(unsigned char)q[j]<32||(unsigned char)q[j]==127)return 0;
  if(!end)break;q=end+1;
 }return 1;
}
static int join(char*out,size_t n,const char*a,const char*b){int k=snprintf(out,n,"%s%s",a,b);return k<0||(size_t)k>=n?-1:0;}
static int folded(const char*a,const unsigned char*b,size_t n){
 if(strlen(a)!=n)return 0;for(size_t i=0;i<n;i++){unsigned x=(unsigned char)a[i],y=b[i];if(x>='A'&&x<='Z')x+=32;if(y>='A'&&y<='Z')y+=32;if(x!=y)return 0;}return 1;
}
/* Exact version1 writer profile. IDs permit a small bounded uniqueness table;
 * neither source extensions nor original logical names are rewritten here. */
static uint32_t physical_id(const char*logical,const char*physical){
 if(!strcmp(physical,"BOOT.CFG"))return !strcmp(logical,physical)?0xfffffffeu:0;
 if(!strcmp(physical,"SAVEICON.PNG"))return !strcmp(logical,physical)?0xffffffffu:0;
 if(strlen(physical)!=17||memcmp(physical,"DATA/D",6)||memcmp(physical+13,".BIN",4))return 0;
 uint32_t id=0;for(unsigned i=6;i<13;i++){if(physical[i]<'0'||physical[i]>'9')return 0;id=id*10u+(unsigned)(physical[i]-'0');}
 return id;
}
static int map_ok(const void*data,size_t n){
 const unsigned char*p=data; if(!p||n<20||n>262144||memcmp(p,"P2RCPATH",8)||u32(p+8)!=1||u32(p+12)>4096||hle_st_crc32(p+20,n-20)!=u32(p+16))return -1;
 size_t at=20;char prev[512]="";uint32_t physical_ids[4096];
 for(uint32_t i=0;i<u32(p+12);i++){
  if(n-at<4)return -1;unsigned a=u16(p+at),b=u16(p+at+2);at+=4;
  if(!a||a>511||!b||b>63||a+b>n-at)return -1;
  char x[512],y[64];memcpy(x,p+at,a);x[a]=0;memcpy(y,p+at+a,b);y[b]=0;
  if(strlen(x)!=a||strlen(y)!=b||!relative(x)||!relative(y)||!utf8((const unsigned char*)x,a)||(i&&strcmp(prev,x)>=0))return -1;
  uint32_t id=physical_id(x,y);if(!id)return -1;
  for(uint32_t j=0;j<i;j++)if(physical_ids[j]==id)return -1;physical_ids[i]=id;
  strcpy(prev,x);at+=a+b;
 }return at==n?0:-1;
}
int hle_bundle_init(HleBundle*b,const char*exe,const char*d,size_t dn,const void*map,size_t mn){
 if(!b||!exe||strlen(exe)>=sizeof b->assets)return -1;
 memset(b,0,sizeof *b);b->iso=disc_device(exe);
 if(b->iso)strcpy(b->assets,"disc0:/PSP_GAME/USRDIR/");
 else{strcpy(b->assets,exe);char*p=strrchr(b->assets,'/');if(!p)return -1;p[1]=0;}
 if(!dn)return b->iso?-1:0;
 if(!d||dn>4096||d[dn-1]!='\n'||memchr(d,0,dn))return -1;
 unsigned seen=0;char state[64]="";
 for(size_t at=0;at<dn;){const char*end=memchr(d+at,'\n',dn-at);if(!end)return -1;size_t n=(size_t)(end-d-at);const char*line=d+at;at+=n+1;
  if(n&&line[n-1]=='\r')n--;if(!n)continue;
  const char*eq=memchr(line,'=',n);if(!eq)return -1;size_t k=(size_t)(eq-line),v=n-k-1;unsigned flag=0;char*out=0;size_t cap=0;
#define KEY(name,bit,target) if(k==sizeof(name)-1&&!memcmp(line,name,k)){flag=bit;out=target;cap=sizeof(target);}
  char schema[4]="",key[40]="";
  KEY("schema",1,schema)else KEY("game_id",2,b->game_id)else KEY("state_id",4,state)else KEY("game_name",8,b->game_name)else KEY("key",16,key)else KEY("title",32,b->title)else KEY("legacy",64,b->legacy)else return -1;
#undef KEY
  if(seen&flag||decode(out,cap,eq+1,v)<0)return -1;seen|=flag;
  if(flag==1&&strcmp(schema,"1"))return -1;
  if(flag==16){if(strlen(key)!=32)return -1;for(unsigned j=0;j<16;j++){if(hex(key[2*j])<0||hex(key[2*j+1])<0)return -1;b->key[j]=(unsigned char)(hex(key[2*j])*16+hex(key[2*j+1]));}}
 }
 if((seen&63)!=63||!*b->game_id||!*b->title||strlen(state)!=32||strlen(b->game_name)!=12||memcmp(b->game_name,"P2RC",4))return -1;
 for(unsigned i=0;i<32;i++)if(!((state[i]>='0'&&state[i]<='9')||(state[i]>='a'&&state[i]<='f')))return -1;
 for(unsigned i=4;i<12;i++)if(!((b->game_name[i]>='0'&&b->game_name[i]<='9')||(b->game_name[i]>='A'&&b->game_name[i]<='F')))return -1;
 if(*b->legacy){char old[256];strcpy(old,b->legacy);size_t l=strlen(old);if(l&&old[l-1]=='/')old[l-1]=0;
  static const char prefix[]="ms0:/PSP/GAME/PS2RC_";
  char own[256];strcpy(own,b->assets);size_t n=strlen(own);if(n&&own[n-1]=='/')own[--n]=0;
  /* In-place updates may have a user-renamed folder: only this EBOOT's
     own direct GAME child gains the self exception. */
  int self=!b->iso&&n>14&&folded("ms0:/PSP/GAME/",(const unsigned char*)own,14)&&
           !strchr(own+14,'/')&&folded(old,(const unsigned char*)own,n);
  if((strncmp(old,prefix,sizeof prefix-1)&&!self)||!relative(old+5))return -1;}
 if(snprintf(b->state,sizeof b->state,"ms0:/PSP/PS2RC/%s/",state)>=(int)sizeof b->state)return -1;
 if((mn&&map_ok(map,mn)<0)||(b->iso&&!mn))return -1;
 b->map=map;b->map_size=mn;b->enabled=1;return 0;
}
int hle_bundle_asset(const HleBundle*b,const char*logical,char*out,size_t n){
 if(!b||!relative(logical))return -1;
 if(!b->map)return join(out,n,b->assets,logical);
 const unsigned char*p=b->map;size_t at=20,chosen=0;unsigned length=0,matches=0;
 for(uint32_t i=0;i<u32(p+12);i++){unsigned a=u16(p+at),c=u16(p+at+2);at+=4;
  if(strlen(logical)==a&&!memcmp(logical,p+at,a)){chosen=at+a;length=c;matches=1;break;}
  if(folded(logical,p+at,a)){chosen=at+a;length=c;matches++;}at+=a+c;
 }
 if(matches!=1)return -1;char physical[64];memcpy(physical,p+chosen,length);physical[length]=0;return join(out,n,b->assets,physical);
}
int hle_bundle_state(const HleBundle*b,const char*relative_path,char*out,size_t n){
 if(!b||!b->enabled||!relative(relative_path))return -1;return join(out,n,b->state,relative_path);
}

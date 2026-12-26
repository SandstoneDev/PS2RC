#include "hle_save_tree.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct {unsigned char *p; uint32_t size,cap,reads,writes,max_read,max_write,fail_read,fail_write;} Mem;
static int64_t rd(void *v,uint32_t off,void *dst,uint32_t n){
 Mem*m=v;m->reads++;if(n>m->max_read)m->max_read=n;
 if(off>m->size||n>m->size-off)return-1;
 if(m->fail_read==m->reads)return n?(int64_t)n-1:-1;
 memcpy(dst,m->p+off,n);return n;
}
static int64_t wr(void *v,uint32_t off,const void *src,uint32_t n){
 Mem*m=v;m->writes++;if(n>m->max_write)m->max_write=n;
 if(off>m->cap||n>m->cap-off)return-1;
 if(m->fail_write==m->writes)return n?(int64_t)n-1:-1;
 memcpy(m->p+off,src,n);if(off+n>m->size)m->size=off+n;return n;
}
static int64_t payload(void *v,const char *path,uint32_t off,void *dst,uint32_t n){
 (void)path;uint32_t*max=v;if(n>*max)*max=n;
 unsigned char*p=dst;for(uint32_t i=0;i<n;i++)p[i]=(unsigned char)((off+i)*37u+11u);return n;
}
static uint32_t crc(const unsigned char*p,size_t n){uint32_t c=~0u;while(n--){c^=*p++;for(int i=0;i<8;i++)c=c&1?(c>>1)^0xedb88320u:c>>1;}return~c;}
static void put16(unsigned char*p,uint16_t n){p[0]=(unsigned char)n;p[1]=(unsigned char)(n>>8);}
static void put32(unsigned char*p,uint32_t n){for(int i=0;i<4;i++)p[i]=(unsigned char)(n>>(i*8));}
static uint32_t get32(const unsigned char*p){return(uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;}
static void normalize(Mem*m){put32(m->p+36,crc(m->p+48,m->size-48));put32(m->p+40,0);put32(m->p+40,crc(m->p,48));}
static void reset(Mem*m){m->reads=m->writes=m->max_read=m->max_write=m->fail_read=m->fail_write=0;}
static void fill(HleStEntry*e){
 memset(e,0,4*sizeof*e);e[0].is_dir=1;e[0].mode=0x8427;e[0].dir_slots=6;e[0].deleted_slots=1;
 strcpy(e[1].path,"D");e[1].is_dir=1;e[1].mode=0x8427;e[1].dir_slots=4;
 strcpy(e[2].path,"D/F");e[2].size=17;e[2].mode=0x8497;e[2].order=12;
 strcpy(e[3].path,"D/G");e[3].size=3;e[3].mode=0x8497;e[3].order=1;
 for(int i=0;i<4;i++){e[i].ctime=(HleStDate){59,58,23,31,12,2026};e[i].mtime=(HleStDate){0,0,0,1,1,2000};}
}
static int decode(Mem*m,HleStEntry*e,HleStSummary*s,unsigned char*scratch){HleStIO io={m,rd,wr};return hle_st_decode(&io,m->size,"OWNED",e,512,s,scratch,512);}
static uint32_t rng=0x28a14375u;
static uint32_t next(void){rng^=rng<<13;rng^=rng>>17;rng^=rng<<5;return rng;}
int main(void){
 Mem a={.p=malloc(HLE_ST_MAX_BYTES+1024),.cap=HLE_ST_MAX_BYTES+1024},b={.p=malloc(HLE_ST_MAX_BYTES+1024),.cap=HLE_ST_MAX_BYTES+1024};assert(a.p&&b.p);
 HleStIO ai={&a,rd,wr},bi={&b,rd,wr};
 HleStEntry *e=calloc(513,sizeof*e),*out=malloc(512*sizeof*out);assert(e&&out);
 HleStSummary s,t;struct{unsigned char before[16],scratch[512],after[16];} guard;
 memset(&guard,0xA7,sizeof guard);uint32_t size=0,max_payload=0;fill(e);
 assert(hle_st_encode(&ai,"OWNED",7,1,e,4,payload,&max_payload,guard.scratch,512,&size)==0);
 assert(size==48+5+48*4+1+3+3+17+3);assert(!memcmp(a.p,"P2RCSAVE",8));
 assert(get32(a.p+8)==1&&get32(a.p+12)==1&&get32(a.p+16)==7&&get32(a.p+20)==0);
 assert(a.p[24]==5&&a.p[25]==0&&a.p[26]==4&&a.p[27]==0);
 assert(get32(a.p+28)==size-48&&get32(a.p+32)==20&&get32(a.p+44)==0);
 assert(decode(&a,out,&s,guard.scratch)==0&&s.count==4&&s.generation==7);
 uint32_t rec[4]={53,101,150,218};
 for(unsigned i=0;i<4;i++){
  unsigned char*r=a.p+rec[i];assert(r[1]==0&&r[6]==0&&r[7]==0&&get32(r+44)==0&&r[28]==0&&r[36]==0);
  assert(r[29]==59&&r[30]==58&&r[31]==23&&r[32]==31&&r[33]==12&&r[34]==0xea&&r[35]==7);
 }
 assert(out[2].payload_offset==201&&out[3].payload_offset==269&&a.max_read<=512&&a.max_write<=512&&max_payload<=512);
 unsigned char *gold=malloc(size);assert(gold);memcpy(gold,a.p,size);uint32_t small=size;
 unsigned rejected=0;
 for(unsigned i=0;i<4;i++)for(unsigned j=0;j<7;j++){
  unsigned off=(unsigned[]){1,6,7,28,36,44,47}[j];memcpy(b.p,gold,small);b.size=small;b.p[rec[i]+off]=1;normalize(&b);
  assert(decode(&b,out,&s,guard.scratch)<0);rejected++;
 }
 for(unsigned i=0;i<9;i++){
  memcpy(b.p,gold,small);b.size=small;
  switch(i){
   case 0:memcpy(b.p+198,"../",3);break;
   case 1:memcpy(b.p+198,"X/F",3);break;
   case 2:memcpy(b.p+198,"D//",3);break;
   case 3:memcpy(b.p+198,"D:F",3);break;
   case 4:memcpy(b.p+198,"D\\F",3);break;
   case 5:memcpy(b.p+198,"/XF",3);break;
   case 6:b.p[199]=0;break;
   case 7:memcpy(b.p+266,"D/F",3);break;
   case 8:put16(b.p+150+4,0xffff);break;
  }
  normalize(&b);assert(decode(&b,out,&s,guard.scratch)<0);rejected++;
 }
 for(unsigned i=0;i<10;i++){
  memcpy(b.p,gold,small);b.size=small;
  switch(i){
   case 0:put16(b.p+26,0);break;case 1:put16(b.p+26,513);break;case 2:put16(b.p+26,3);break;
   case 3:put32(b.p+28,UINT32_MAX);break;case 4:put32(b.p+32,HLE_ST_MAX_PAYLOAD+1);break;
   case 5:put32(b.p+150+20,UINT32_MAX);break;case 6:b.p[53]=1;break;
   case 7:b.p[150]=3;break;case 8:put32(b.p+101+24,1);break;case 9:put32(b.p+150+24,0);break;
  }
  normalize(&b);assert(decode(&b,out,&s,guard.scratch)<0);rejected++;
 }
 /* NonUTF8 bytes are preserved, rather than decoded or normalized. */
 memcpy(b.p,gold,small);b.size=small;b.p[200]=0xFF;normalize(&b);assert(decode(&b,out,&s,guard.scratch)==0);assert((unsigned char)out[2].path[2]==0xFF);
 /* No unvalidated output or short I/O can be mistaken for a valid generation. */
 for(unsigned n=1;n<=15;n++){
  memcpy(b.p,gold,small);b.size=small;reset(&b);b.fail_read=n;int rc=decode(&b,out,&s,guard.scratch);
  assert(rc==HLE_ST_IO||b.reads<n);if(rc)assert(s.count==0);
 }
 for(unsigned n=1;n<=15;n++){
  fill(e);reset(&b);b.fail_write=n;
  int rc=hle_st_encode(&bi,"OWNED",8,1,e,4,payload,&max_payload,guard.scratch,512,&size);
  assert(rc==HLE_ST_IO||b.writes<n);if(rc)assert(size==0);
 }
 memcpy(a.p,gold,small);a.size=small;memcpy(b.p,gold,small);b.size=small;reset(&a);reset(&b);
 assert(hle_st_compare(&ai,small,&bi,small,guard.scratch,512)==1);
 reset(&a);a.fail_read=1;assert(hle_st_compare(&ai,small,&bi,small,guard.scratch,512)==HLE_ST_IO);reset(&a);
 b.p[small-1]^=1;assert(hle_st_compare(&ai,small,&bi,small,guard.scratch,512)==0);
 s=(HleStSummary){.generation=9};t=s;strcpy(s.game_id,"OWNED");strcpy(t.game_id,"OWNED");
 assert(hle_st_select(&s,&t,0)==HLE_ST_CONFLICT&&hle_st_select(&s,&t,1)==0);
 uint64_t gen=77;assert(hle_st_next_generation(UINT64_MAX,&gen)==HLE_ST_GENERATION&&gen==77);
 /* 512 records and bounded scratch; no serialized host structure padding. */
 memset(e,0,513*sizeof*e);e[0].is_dir=1;e[0].dir_slots=1026;
 uint32_t expected=48+5+48*512;
 for(unsigned i=1;i<512;i++){snprintf(e[i].path,sizeof e[i].path,"F%03u",i);expected+=4;}
 reset(&a);assert(hle_st_encode(&ai,"OWNED",10,1,e,512,payload,&max_payload,guard.scratch,512,&size)==0&&size==expected);
 assert(decode(&a,out,&s,guard.scratch)==0&&s.count==512);
 assert(hle_st_encode(&ai,"OWNED",10,1,e,513,payload,&max_payload,guard.scratch,512,&size)==HLE_ST_LIMIT);
 /* The entire maximum payload streams through 512 bytes; +1 refuses before IO. */
 memset(e,0,2*sizeof*e);e[0].is_dir=1;strcpy(e[1].path,"P");e[1].size=HLE_ST_MAX_PAYLOAD;
 reset(&a);assert(hle_st_encode(&ai,"OWNED",11,1,e,2,payload,&max_payload,guard.scratch,512,&size)==0);
 assert(size==48+5+96+1+HLE_ST_MAX_PAYLOAD&&decode(&a,out,&s,guard.scratch)==0&&s.payload_bytes==HLE_ST_MAX_PAYLOAD);
 assert(a.max_read<=512&&a.max_write<=512&&max_payload<=512);
 e[1].size++;reset(&b);assert(hle_st_encode(&bi,"OWNED",12,1,e,2,payload,&max_payload,guard.scratch,512,&size)==HLE_ST_LIMIT&&b.writes==0);
 assert(hle_st_decode(&bi,HLE_ST_MAX_BYTES+1,"OWNED",out,512,&s,guard.scratch,512)==HLE_ST_LIMIT);
 unsigned fuzz_rejected=0;
 for(unsigned n=0;n<4000;n++){
  memcpy(b.p,gold,small);b.size=small;reset(&b);
  unsigned edits=1+next()%4;
  while(edits--){unsigned pos=48+next()%(small-48);b.p[pos]^=(unsigned char)(1+next()%255);}
  normalize(&b);int rc=decode(&b,out,&s,guard.scratch);assert(rc<=0);if(rc)fuzz_rejected++;
 }
 for(unsigned i=0;i<16;i++)assert(guard.before[i]==0xA7&&guard.after[i]==0xA7);
 printf("CODEC_REVIEW_PASS semantic_rejections=%u fuzz4000_rejected=%u full_payload=%u records512 bounded_scratch512 no_padding raw_names short_io compare_conflict overflow\n",rejected,fuzz_rejected,HLE_ST_MAX_PAYLOAD);
 free(gold);free(e);free(out);free(a.p);free(b.p);return 0;
}

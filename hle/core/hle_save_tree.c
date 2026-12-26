/* Versioned, checked save-tree transport. Caller owns all buffers and filesystem
 * publication; decoding never writes files. Paths are raw PS2 bytes, not Unicode.
 * See the private format specification for the explicit little-endian wire. */
#include "hle_save_tree.h"
#include <string.h>

static uint16_t u16(const unsigned char *p) { return (uint16_t)(p[0] | (uint16_t)p[1] << 8); }
static uint32_t u32(const unsigned char *p) { return (uint32_t)p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24; }
static uint64_t u64(const unsigned char *p) { return u32(p) | (uint64_t)u32(p+4)<<32; }
static void p16(unsigned char *p,uint16_t n) { p[0]=(unsigned char)n;p[1]=(unsigned char)(n>>8); }
static void p32(unsigned char *p,uint32_t n) { for(unsigned i=0;i<4;i++)p[i]=(unsigned char)(n>>(8*i)); }
static void p64(unsigned char *p,uint64_t n) { p32(p,(uint32_t)n);p32(p+4,(uint32_t)(n>>32)); }
static size_t bounded_len(const char *p,size_t cap) { size_t n=0;while(n<cap&&p[n])n++;return n; }

/* A 16-entry mathematical CRC table keeps the codec small and immutable/thread-safe. */
static uint32_t crc_update(uint32_t c,const void *data,size_t n)
{
    static const uint32_t table[16]={0x00000000u,0x1db71064u,0x3b6e20c8u,0x26d930acu,
        0x76dc4190u,0x6b6b51f4u,0x4db26158u,0x5005713cu,0xedb88320u,0xf00f9344u,
        0xd6d6a3e8u,0xcb61b38cu,0x9b64c2b0u,0x86d3d2d4u,0xa00ae278u,0xbdbdf21cu};
    const unsigned char *p=data;
    while(n--){c^=*p++;c=(c>>4)^table[c&15u];c=(c>>4)^table[c&15u];}
    return c;
}
uint32_t hle_st_crc32(const void *p,size_t n) { return ~crc_update(~0u,p,n); }

static int read_at(const HleStIO *io,uint32_t off,void *p,uint32_t n)
{ return io&&io->read&&io->read(io->ctx,off,p,n)==(int64_t)n ? 0:HLE_ST_IO; }
static int write_at(const HleStIO *io,uint32_t off,const void *p,uint32_t n)
{ return io&&io->write&&io->write(io->ctx,off,p,n)==(int64_t)n ? 0:HLE_ST_IO; }
static int crc_range(const HleStIO *io,uint32_t off,uint32_t n,void *scratch,uint32_t cap,uint32_t *out)
{
    uint32_t c=~0u;
    while(n){uint32_t take=n<cap?n:cap;if(read_at(io,off,scratch,take))return HLE_ST_IO;
        c=crc_update(c,scratch,take);off+=take;n-=take;}
    *out=~c;return 0;
}
static int path_ok(const char *p,size_t n)
{
    if(!n)return 1;
    if(p[0]=='/'||p[n-1]=='/')return 0;
    size_t start=0;
    for(size_t i=0;i<=n;i++){
        if(i<n&&(p[i]==':'||p[i]=='\\'))return 0;
        if(i==n||p[i]=='/'){
            size_t len=i-start;
            if(!len||(len==1&&p[start]=='.')||(len==2&&p[start]=='.'&&p[start+1]=='.'))return 0;
            start=i+1;
        }
    }
    return 1;
}
static int entries_ok(const HleStEntry *e,uint32_t n,uint32_t *payload,uint32_t *body)
{
    uint64_t total=0,data=0;
    size_t lengths[HLE_ST_MAX_ENTRIES];
    if(!e||!n)return HLE_ST_FORMAT;
    if(n>HLE_ST_MAX_ENTRIES)return HLE_ST_LIMIT;
    for(uint32_t i=0;i<n;i++){
        size_t len=bounded_len(e[i].path,sizeof e[i].path);
        lengths[i]=len;
        if(len==sizeof e[i].path||!path_ok(e[i].path,len)||e[i].is_dir>1)return HLE_ST_FORMAT;
        if((i==0&&(!e[i].is_dir||len))||(i>0&&!len))return HLE_ST_FORMAT;
        if(e[i].is_dir&&e[i].size)return HLE_ST_FORMAT;
        if(e[i].dir_slots>1026u||e[i].deleted_slots>e[i].dir_slots)return HLE_ST_FORMAT;
        for(uint32_t j=0;j<i;j++)if(!strcmp(e[i].path,e[j].path))return HLE_ST_FORMAT;
        data+=e[i].size;total+=48u+len+e[i].size;
        if(data>HLE_ST_MAX_PAYLOAD||total>HLE_ST_MAX_BYTES)return HLE_ST_LIMIT;
    }
    /* Every path must pass its bounded validation before parent lookup can
       inspect a later record. Never strlen an unvalidated caller record. */
    for(uint32_t i=1;i<n;i++){
        const char *slash=strrchr(e[i].path,'/');size_t parent=slash?(size_t)(slash-e[i].path):0;
        int found=0;
        for(uint32_t j=0;j<n;j++)if(e[j].is_dir&&lengths[j]==parent&&!memcmp(e[i].path,e[j].path,parent)){found=1;break;}
        if(!found)return HLE_ST_FORMAT;
    }
    *payload=(uint32_t)data;*body=(uint32_t)total;return 0;
}
static void date_put(unsigned char *p,const HleStDate *d)
{ p[0]=0;p[1]=d->sec;p[2]=d->min;p[3]=d->hour;p[4]=d->day;p[5]=d->month;p16(p+6,d->year); }
static HleStDate date_get(const unsigned char *p)
{ HleStDate d={p[1],p[2],p[3],p[4],p[5],u16(p+6)};return d; }

int hle_st_encode(const HleStIO *io,const char *gid,uint64_t generation,int formatted,
                  const HleStEntry *entries,uint32_t count,HleStReadData reader,void *reader_ctx,
                  void *scratch,uint32_t scratch_n,uint32_t *size_out)
{
    unsigned char h[48]={0},r[48];uint32_t payload,body;
    if(size_out)*size_out=0;
    if(!gid||!scratch||scratch_n<512u||!size_out||!reader||!io||!io->read||!io->write)return HLE_ST_FORMAT;
    size_t gidlen=bounded_len(gid,64);if(!gidlen||gidlen>=64||(formatted!=0&&formatted!=1))return HLE_ST_FORMAT;
    int rc=entries_ok(entries,count,&payload,&body);if(rc)return rc;
    if((uint64_t)body+gidlen+48u>HLE_ST_MAX_BYTES)return HLE_ST_LIMIT;
    uint32_t total=48u+(uint32_t)gidlen+body;
    if(write_at(io,0,h,48)||write_at(io,48,gid,(uint32_t)gidlen))return HLE_ST_IO;
    uint32_t pos=48u+(uint32_t)gidlen;
    for(uint32_t i=0;i<count;i++){
        const HleStEntry *e=&entries[i];uint32_t len=(uint32_t)strlen(e->path),rec=pos;
        memset(r,0,sizeof r);r[0]=e->is_dir?2:1;p16(r+2,e->mode);p16(r+4,(uint16_t)len);
        p32(r+8,e->order);p32(r+12,e->dir_slots);p32(r+16,e->deleted_slots);p32(r+20,e->size);
        date_put(r+28,&e->ctime);date_put(r+36,&e->mtime);
        if(write_at(io,pos,r,48)||write_at(io,pos+48,e->path,len))return HLE_ST_IO;
        pos+=48u+len;uint32_t off=0,c=~0u;
        while(off<e->size){uint32_t take=e->size-off;if(take>scratch_n)take=scratch_n;
            if(reader(reader_ctx,e->path,off,scratch,take)!=(int64_t)take||write_at(io,pos,scratch,take))return HLE_ST_IO;
            c=crc_update(c,scratch,take);off+=take;pos+=take;}
        p32(r,~c);if(write_at(io,rec+24,r,4))return HLE_ST_IO;
    }
    if(pos!=total)return HLE_ST_FORMAT;
    uint32_t body_crc;if(crc_range(io,48,total-48,scratch,scratch_n,&body_crc))return HLE_ST_IO;
    memcpy(h,"P2RCSAVE",8);p32(h+8,1);p32(h+12,(uint32_t)formatted);p64(h+16,generation);
    p16(h+24,(uint16_t)gidlen);p16(h+26,(uint16_t)count);p32(h+28,total-48);p32(h+32,payload);p32(h+36,body_crc);
    p32(h+40,hle_st_crc32(h,48));if(write_at(io,0,h,48))return HLE_ST_IO;
    *size_out=total;return 0;
}

int hle_st_decode(const HleStIO *io,uint32_t size,const char *expected,HleStEntry *entries,uint32_t capacity,
                  HleStSummary *summary,void *scratch,uint32_t scratch_n)
{
    unsigned char h[48],r[48];char gid[64];uint32_t c;
    if(!expected||!entries||!summary||!scratch||scratch_n<512)return HLE_ST_FORMAT;
    memset(summary,0,sizeof *summary);
    if(size<48)return HLE_ST_FORMAT;if(size>HLE_ST_MAX_BYTES)return HLE_ST_LIMIT;
    if(read_at(io,0,h,48))return HLE_ST_IO;
    if(memcmp(h,"P2RCSAVE",8)||u32(h+8)!=1||(u32(h+12)&~1u)||u32(h+44))return HLE_ST_FORMAT;
    c=u32(h+40);p32(h+40,0);if(hle_st_crc32(h,48)!=c)return HLE_ST_FORMAT;
    uint32_t gidlen=u16(h+24),count=u16(h+26),body=u32(h+28),payload=u32(h+32);
    if(!gidlen||gidlen>=64||!count)return HLE_ST_FORMAT;
    if(count>HLE_ST_MAX_ENTRIES||count>capacity||payload>HLE_ST_MAX_PAYLOAD)return HLE_ST_LIMIT;
    if(body!=size-48||gidlen>body)return HLE_ST_FORMAT;
    if(crc_range(io,48,body,scratch,scratch_n,&c))return HLE_ST_IO;
    if(c!=u32(h+36))return HLE_ST_FORMAT;
    if(read_at(io,48,gid,gidlen))return HLE_ST_IO;
    if(memchr(gid,0,gidlen))return HLE_ST_FORMAT;gid[gidlen]=0;
    if(strcmp(expected,gid))return HLE_ST_IDENTITY;
    uint32_t pos=48u+gidlen;uint64_t sum=0;
    for(uint32_t i=0;i<count;i++){
        if((uint64_t)pos+48u>size)return HLE_ST_FORMAT;
        if(read_at(io,pos,r,48))return HLE_ST_IO;
        if((r[0]!=1&&r[0]!=2)||r[1]||u16(r+6)||u32(r+44)||r[28]||r[36])return HLE_ST_FORMAT;
        HleStEntry *e=&entries[i];memset(e,0,sizeof *e);
        uint32_t len=u16(r+4);if(len>=sizeof e->path)return HLE_ST_LIMIT;
        pos+=48;if((uint64_t)pos+len>size)return HLE_ST_FORMAT;
        if(read_at(io,pos,e->path,len))return HLE_ST_IO;
        if(memchr(e->path,0,len))return HLE_ST_FORMAT;e->path[len]=0;pos+=len;
        e->is_dir=r[0]==2;e->mode=u16(r+2);e->order=u32(r+8);e->dir_slots=u32(r+12);e->deleted_slots=u32(r+16);
        e->size=u32(r+20);e->payload_crc=u32(r+24);e->ctime=date_get(r+28);e->mtime=date_get(r+36);e->payload_offset=pos;
        if((uint64_t)pos+e->size>size)return HLE_ST_FORMAT;
        if(e->is_dir&&(e->size||e->payload_crc))return HLE_ST_FORMAT;
        if(crc_range(io,pos,e->size,scratch,scratch_n,&c))return HLE_ST_IO;
        if(c!=e->payload_crc)return HLE_ST_FORMAT;
        sum+=e->size;if(sum>HLE_ST_MAX_PAYLOAD)return HLE_ST_LIMIT;pos+=e->size;
    }
    if(pos!=size||sum!=payload)return HLE_ST_FORMAT;
    uint32_t check_payload,check_body;int rc=entries_ok(entries,count,&check_payload,&check_body);if(rc)return rc;
    if(check_payload!=payload||(uint64_t)check_body+gidlen!=body)return HLE_ST_FORMAT;
    memcpy(summary->game_id,gid,gidlen+1);summary->generation=u64(h+16);summary->count=count;
    summary->formatted=u32(h+12);summary->total_bytes=size;summary->body_crc=u32(h+36);summary->payload_bytes=payload;
    return 0;
}
int hle_st_compare(const HleStIO *a,uint32_t an,const HleStIO *b,uint32_t bn,void *scratch,uint32_t cap)
{
    if(an!=bn)return 0;if(!scratch||cap<512)return HLE_ST_FORMAT;
    unsigned char *x=scratch,*y=x+cap/2;uint32_t take_max=cap/2,off=0;
    while(off<an){uint32_t take=an-off;if(take>take_max)take=take_max;
        if(read_at(a,off,x,take)||read_at(b,off,y,take))return HLE_ST_IO;
        if(memcmp(x,y,take))return 0;off+=take;}
    return 1;
}
int hle_st_select(const HleStSummary *a,const HleStSummary *b,int equal_bytes)
{
    if(!a&&!b)return HLE_ST_MISSING;if(!a)return 1;if(!b)return 0;
    if(strcmp(a->game_id,b->game_id))return HLE_ST_IDENTITY;
    if(a->generation==b->generation)return equal_bytes?0:HLE_ST_CONFLICT;
    return a->generation>b->generation?0:1;
}
int hle_st_next_generation(uint64_t current,uint64_t *next)
{
    if(!next)return HLE_ST_FORMAT;if(current==UINT64_MAX)return HLE_ST_GENERATION;
    *next=current+1;return 0;
}

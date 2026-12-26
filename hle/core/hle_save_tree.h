/* Portable PS2RC save-tree wire codec; no platform SDK or guest pointers. */
#ifndef HLE_SAVE_TREE_H
#define HLE_SAVE_TREE_H
#include <stdint.h>
#include <stddef.h>
#define HLE_ST_MAX_ENTRIES 512u
#define HLE_ST_MAX_BYTES (9u*1024u*1024u)
#define HLE_ST_MAX_PAYLOAD (8u*1024u*1024u)
enum { HLE_ST_OK=0,HLE_ST_IO=-1,HLE_ST_FORMAT=-2,HLE_ST_IDENTITY=-3,HLE_ST_LIMIT=-4,HLE_ST_CONFLICT=-5,HLE_ST_GENERATION=-6,HLE_ST_MISSING=-7 };
typedef struct {uint8_t sec,min,hour,day,month;uint16_t year;} HleStDate;
typedef struct {
 char path[512]; uint32_t size,order,dir_slots,deleted_slots;uint16_t mode;uint8_t is_dir;
 HleStDate ctime,mtime;uint32_t payload_offset,payload_crc;
} HleStEntry;
typedef struct {char game_id[64];uint64_t generation;uint32_t count,formatted,total_bytes,body_crc,payload_bytes;} HleStSummary;
typedef struct {void *ctx;int64_t (*read)(void*,uint32_t,void*,uint32_t);int64_t (*write)(void*,uint32_t,const void*,uint32_t);} HleStIO;
typedef int64_t (*HleStReadData)(void*,const char*,uint32_t,void*,uint32_t);
uint32_t hle_st_crc32(const void*,size_t);
int hle_st_encode(const HleStIO*,const char*,uint64_t,int,const HleStEntry*,uint32_t,HleStReadData,void*,void*,uint32_t,uint32_t*);
int hle_st_decode(const HleStIO*,uint32_t,const char*,HleStEntry*,uint32_t,HleStSummary*,void*,uint32_t);
int hle_st_compare(const HleStIO*,uint32_t,const HleStIO*,uint32_t,void*,uint32_t);
int hle_st_select(const HleStSummary*,const HleStSummary*,int);
int hle_st_next_generation(uint64_t,uint64_t*);
#endif

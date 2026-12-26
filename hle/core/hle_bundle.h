#ifndef HLE_BUNDLE_H
#define HLE_BUNDLE_H
#include <stddef.h>
#include <stdint.h>
typedef struct {
 int enabled,iso;
 char assets[256],state[256],game_id[64],game_name[13],title[128],legacy[256];
 unsigned char key[16];
 const unsigned char *map; size_t map_size;
} HleBundle;
/* No allocation or I/O. Descriptor/map storage remains owned by the caller. */
int hle_bundle_init(HleBundle*,const char *executable,const char *descriptor,size_t descriptor_size,
                    const void *map,size_t map_size);
int hle_bundle_asset(const HleBundle*,const char *logical,char *out,size_t capacity);
int hle_bundle_state(const HleBundle*,const char *relative,char *out,size_t capacity);
#endif

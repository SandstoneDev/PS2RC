#ifndef HLE_PATHS_PSP_H
#define HLE_PATHS_PSP_H
#include "hle_bundle.h"
const HleBundle *hle_paths_bundle(void);
int hle_paths_init(const char *executable);
/* Legacy returns original EBOOT root; bundled products return writable state root. */
const char *hle_paths_write_root(void);
const char *hle_paths_asset_root(void);
int hle_paths_asset(const char*,char*,size_t);
/* Absolute package paths are resolved too; writable paths are never mapped. */
int hle_paths_resolve_read(const char*,char*,size_t);
/* A settings copy of version 0.3.0 in the state folder -> the game folder: 1 moved, 0 none, -1 not possible. */
int hle_paths_cfg_adopt(const char *name);
int hle_paths_module(const char*,char*,size_t);
#endif

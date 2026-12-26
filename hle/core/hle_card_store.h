/* Owned local checkpoint store; no guest memory, SDK utility, or libmc coupling. */
#ifndef HLE_CARD_STORE_H
#define HLE_CARD_STORE_H
#include "hle_save_tree.h"

/* stat: OK with size/type; MISSING only for ENOENT; every other failure is IO.
 * mkdir is checked exclusive creation. rename is atomic and must durably sync
 * affected directory/volume metadata before reporting success.
 * flush must flush file data durably before returning OK. close is called once.
 * Optional remove is used ONLY for a fully validated older INACTIVE slot while
 * the selected other slot and closed verified .new both remain intact. Corrupt
 * evidence and restoration trees are never deleted. Without remove, old
 * inactive generations are retained in unique archives. */
typedef struct {
 void *ctx;
 void *(*open)(void*,const char*,const char*);
 int64_t (*read)(void*,void*,void*,uint32_t);
 int64_t (*write)(void*,void*,const void*,uint32_t);
 int (*seek)(void*,void*,uint32_t);
 int (*flush)(void*,void*);
 int (*close)(void*,void*);
 int (*stat)(void*,const char*,uint32_t*,int*);
 int (*mkdir)(void*,const char*);
 int (*rename)(void*,const char*,const char*);
 int (*remove)(void*,const char*);
} HleCsFs;

typedef struct {char root[512];HleCsFs fs;} HleCsStore;
#define HLE_CS_PATH_MAX 1152u
typedef struct {HleCsStore *store;void *handle;uint32_t size;HleStIO io;char path[HLE_CS_PATH_MAX];} HleCsFile;
typedef struct {int status[2],selected;HleStSummary summary[2];} HleCsChoice;

const HleCsFs *hle_cs_default_fs(void);
int hle_cs_init(HleCsStore*,const char *owned_state_root,const HleCsFs*);
int hle_cs_file_open(HleCsStore*,HleCsFile*,const char *path,int write);
int hle_cs_file_close(HleCsFile*,int flush);
/* Header CRC and fixed lengths/bounds only; not a full body validity claim. */
int hle_cs_header_capacity(HleCsStore*,int slot,uint32_t *count);
int hle_cs_read(HleCsStore*,int slot,const char *identity,HleStEntry*,uint32_t capacity,
                HleStSummary*,void *scratch,uint32_t scratch_size);
/* Missing only when BOTH slots are absent. Corrupt-one fallback is recorded in
 * status[]. IO / identity errors fail closed. Equal generations compare bytes.
 * On success entries describes the chosen generation. selected=-1 on no choice. */
int hle_cs_scan(HleCsStore*,const char *identity,HleStEntry*,uint32_t capacity,
                HleCsChoice*,void *scratch,uint32_t scratch_size);
/* entries is the snapshot input until encode completes, then a reusable decoder
 * array. At least max(count, existing-card-count) capacity is required; pass512.
 * generation is next current generation (1 for an initially absent store).
 * Same generation + identical bytes is idempotent; different bytes is conflict.
 * All candidates are owned derived files, retained on failure. No live slot is
 * overwritten until closed candidate data was fully reread and validated. */
int hle_cs_publish(HleCsStore*,const char *identity,uint64_t generation,int formatted,
                  HleStEntry*,uint32_t count,uint32_t capacity,HleStReadData,void *reader_ctx,
                  HleCsChoice*,void *scratch,uint32_t scratch_size);
/* Native/import source must remain immutable for the call; file-wrapper sources
 * aliasing owned candidate names are rejected before any writes. Older input leaves latest local
 * generation selected; equal generation must be byte-identical. */
int hle_cs_import(HleCsStore*,const HleStIO *source,uint32_t source_size,const char *identity,
                 HleStEntry*,uint32_t capacity,HleCsChoice*,void *scratch,uint32_t scratch_size);
/* Destination MUST NOT exist. Creates all directory records before files, by
 * depth, independently of wire order. On any failure destination remains an
 * unpublished owned tree; source and previous trees are never modified.
 * Caller retains decoded metadata for libmc's metadata lookup. */
int hle_cs_restore(HleCsStore*,int slot,const char *identity,const char *new_owned_root,
                  HleStEntry*,uint32_t capacity,HleStSummary*,void *scratch,uint32_t scratch_size);
#endif

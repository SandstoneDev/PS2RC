/* Windows-created FAT 8.3 entries can be enumerated uppercase by the PSP.
 * Restore only the four fixed metadata names in this pack's own save folder.
 * Guest libmc names remain case-sensitive; save data and other cards are untouched.
 * PSP file access resolves either spelling on the case-insensitive backing FAT.
 */
#include <string.h>
#include "hle_memcard.h"

int __real_hle_plat_mc_list(const char *, HleMcListFn, void *);

typedef struct { HleMcListFn fn; void *ctx; } McNames;

static void entry(void *opaque, const char *name, int is_dir, uint32_t size,
                  const HleMcTime *mtime, const HleMcTime *ctime)
{
    static const char *const upper[] = {"ICON.SYS", "SAICON.ICN", "SAICON2.ICN", "SAICON3.ICN"};
    static const char *const lower[] = {"icon.sys", "saicon.icn", "saicon2.icn", "saicon3.icn"};
    McNames *call = opaque;
    if (!is_dir)
        for (unsigned i = 0; i < sizeof upper / sizeof *upper; i++)
            if (!strcmp(name, upper[i])) { name = lower[i]; break; }
    call->fn(call->ctx, name, is_dir, size, mtime, ctime);
}

int __wrap_hle_plat_mc_list(const char *dir, HleMcListFn fn, void *ctx)
{
    size_t n = strlen(dir);
    while (n && dir[n - 1] == '/') n--;
    size_t start = n;
    while (start && dir[start - 1] != '/') start--;
    static const char own[] = "BASLUS-20946GTA50000";
    if (n - start != sizeof own - 1 || memcmp(dir + start, own, sizeof own - 1))
        return __real_hle_plat_mc_list(dir, fn, ctx);
    McNames call = {fn, ctx};
    return __real_hle_plat_mc_list(dir, entry, &call);
}

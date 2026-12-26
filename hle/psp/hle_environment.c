#include "hle_environment.h"
/* Strict evidence only: hardware safety depends on it.
 * Aliases of one documented protocol are one evidence source. Unknown passes. */
int hle_env_probe(int (*query)(const char *, unsigned *))
{
    static const char *const devices[] = {"kemulator:", "emulator:"};
    for (unsigned i = 0; i < 2; ++i) {
        unsigned out = 0xA5C37E91u;
        int rc = query(devices[i], &out);
        if (rc >= 0 && out == 1u) return 1;
    }
    return 0;
}

/* Only for the optional physical-psp audience; it accepts the risk of a real PSP using one of these names.
   Exact ASCII case-insensitive match only; failed/truncated queries are unknown. */
int hle_env_nickname_blocked(int query_rc, const char *name, size_t capacity)
{
    static const char *const names[] = {"IGAMES", "PPSSPP"};
    if (query_rc < 0 || !name || capacity < 7 || name[6] != '\0') return 0;
    for (unsigned n = 0; n < 2; ++n) {
        unsigned i;
        for (i = 0; i < 6; ++i) {
            unsigned char c = (unsigned char)name[i];
            if (c >= 'a' && c <= 'z') c -= 'a' - 'A';
            if (c != (unsigned char)names[n][i]) break;
        }
        if (i == 6) return 1;
    }
    return 0;
}

#include "hle_chain.h"
#include <string.h>
#include <stdio.h>

static int atom(const char *s, unsigned cap)
{
    unsigned n = 0;
    while (*s) {
        unsigned ch = (unsigned char)*s++;
        if (!((ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') ||
              (ch >= '0' && ch <= '9') || ch == '_' || ch == '-')) return 0;
        if (++n >= cap) return 0;
    }
    return n != 0;
}
int hle_chain_user_stub(uint32_t first, uint32_t second)
{
    /* User exports with attribute 0x4001 link through a syscall in jr-ra's delay slot.
       In particular jr-ra/nop (weak import absent) and every raw jump are refused. */
    return first == 0x03E00008u && (second & 0xFC00003Fu) == 0x0000000Cu;
}
int hle_chain_path(const char *p)
{
    static const char prefix[] = "ms0:/PSP/GAME/PS2RC_";
    char folder[49];
    if (!p || strncmp(p, prefix, sizeof prefix - 1)) return 0;
    p += sizeof prefix - 1;
    const char *slash = strchr(p, '/');
    if (!slash || slash == p || slash - p >= (int)sizeof folder || strcmp(slash, "/EBOOT.PBP")) return 0;
    memcpy(folder, p, (unsigned)(slash - p)); folder[slash - p] = 0;
    return atom(folder, sizeof folder);
}
void hle_chain_init(HleChain *c)
{ memset(c, 0, sizeof *c); c->warmup = 5; c->failed_stage = HLE_CHAIN_STAGES; }
static int same_path(const char *a, const char *b)
{
    while (*a && *b) {
        unsigned x=(unsigned char)*a++, y=(unsigned char)*b++;
        if (x >= 'a' && x <= 'z') x -= 'a'-'A';
        if (y >= 'a' && y <= 'z') y -= 'a'-'A';
        if (x != y) return 0;
    }
    return *a == *b;
}
static int number(const char *s, unsigned max, unsigned *out)
{
    unsigned n = 0;
    if (!*s) return -1;
    for (; *s; s++) {
        if (*s < '0' || *s > '9' || n > max / 10) return -1;
        n = n * 10 + (unsigned)(*s - '0');
        if (n > max) return -1;
    }
    *out = n; return 1;
}
int hle_chain_set(HleChain *c, const char *key, const char *v)
{
    int rc;
    if (!strcmp(key, "chain_next")) {
        rc = strlen(v) < sizeof c->next && (!*v || hle_chain_path(v)) ? 1 : -1;
        if (rc > 0) strcpy(c->next, v);
    } else if (!strcmp(key, "chain_label")) {
        rc = atom(v, sizeof c->label) ? 1 : -1;
        if (rc > 0) strcpy(c->label, v);
    } else if (!strcmp(key, "chain_index")) rc = number(v, HLE_CHAIN_MAX, &c->index);
    else if (!strcmp(key, "chain_count")) rc = number(v, HLE_CHAIN_MAX, &c->count);
    else if (!strcmp(key, "chain_seconds")) rc = number(v, 3600, &c->seconds);
    else if (!strcmp(key, "chain_warmup")) rc = number(v, 60, &c->warmup);
    else return 0;
    c->seen = 1;
    if (rc < 0) c->invalid = 1;
    return rc;
}
int hle_chain_validate(HleChain *c, const char *self)
{
    if (!c->seen) return 0;
    if (c->invalid || !c->seconds || !c->label[0] || !c->index || !c->count || c->index > c->count ||
        !hle_chain_path(self) || (c->index == c->count ? c->next[0] != 0 : !c->next[0]) ||
        (c->next[0] && (!hle_chain_path(c->next) || same_path(self, c->next)))) {
        c->invalid = 1; return -1;
    }
    return 0;
}
int hle_chain_parse(HleChain *c, const char *text, unsigned size)
{
    unsigned pos = size >= 3 && !memcmp(text,"\357\273\277",3) ? 3 : 0;
    while (pos < size) {
        char line[1024];
        unsigned start = pos;
        while (pos < size && text[pos] != '\n' && text[pos] != '\r') pos++;
        unsigned n = pos - start;
        if (pos < size) pos++;
        if (n >= sizeof line) return -1;
        memcpy(line, text + start, n); line[n] = 0;
        if (memchr(line, 0, n)) return -1;
        char *key = line;
        while (*key == ' ' || *key == '\t' || *key == '\r') key++;
        if (!*key || *key == '#' || *key == ';') continue;
        char *eq = strchr(key, '=');
        if (!eq) { if (!strncmp(key,"chain_",6)) return -1; continue; }
        *eq++ = 0;
        char *end = key + strlen(key);
        while (end > key && (end[-1] == ' ' || end[-1] == '\t')) *--end = 0;
        for (char *p=key;*p;p++) if (*p >= 'A' && *p <= 'Z') *p += 'a'-'A';
        while (*eq == ' ' || *eq == '\t') eq++;
        for (char *p=eq;*p;p++) if ((*p=='#' || *p==';') && p>eq && (p[-1]==' ' || p[-1]=='\t')) {
            *p=0; break;
        }
        end = eq + strlen(eq);
        while (end > eq && (end[-1] == ' ' || end[-1] == '\t' || end[-1] == '\r')) *--end = 0;
        if (hle_chain_set(c, key, eq) < 0) return -1;
    }
    return 0;
}
int hle_chain_handoff(HleChain *c, const char *token)
{
    if (!token || !*token) return 0; /* manually launched first stage */
    if (strncmp(token,HLE_CHAIN_ARG,sizeof HLE_CHAIN_ARG-1) || strlen(token) >= HLE_CHAIN_TOKEN) return -1;
    char data[HLE_CHAIN_TOKEN]; strcpy(data,token+sizeof HLE_CHAIN_ARG-1);
    char *index=strchr(data,','), *count=index ? strchr(index+1,',') : 0;
    if (!index || !count || strchr(count+1,',')) return -1;
    *index++=0; *count++=0;
    unsigned i,n;
    if (!atom(data,HLE_CHAIN_LABEL) || number(index,HLE_CHAIN_MAX,&i)<0 || number(count,HLE_CHAIN_MAX,&n)<0 ||
        !c->seen || c->invalid || strcmp(data,c->label) || i != c->index || n != c->count) return -1;
    return 0;
}
static uint32_t le32(const unsigned char *p)
{ return p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24; }
int hle_chain_pbp(const unsigned char *h, unsigned n, uint64_t size)
{
    if (n < 40 || memcmp(h,"\0PBP",4) || le32(h+4) != 0x10000u || size < 44 || size > 64u*1024u*1024u)
        return -1;
    uint32_t last = 40;
    for (unsigned i=0; i<8; i++) {
        uint32_t off = le32(h+8+4*i);
        if (off < last || off > size) return -1;
        last = off;
    }
    return le32(h+32) < le32(h+36) && le32(h+8) < le32(h+12) ? 0 : -1;
}
int hle_chain_tick(HleChain *c, uint64_t now, int active)
{
    /* This clock also drives opted-in scripts when no chain is configured.
       Never rebase backwards: doing so would count the recovered span twice. */
    if (c->clock_started && now < c->last_us) now = c->last_us;
    if (c->clock_started && c->clock_active && active && now >= c->last_us)
        c->active_us += now - c->last_us;
    c->last_us = now; c->clock_started = 1; c->clock_active = active;
    if (!c->seen || c->invalid || !c->seconds) return 0;
    if (c->active_us >= ((uint64_t)c->seconds + c->warmup) * 1000000u) c->due = 1;
    return c->due;
}
int hle_chain_stage(HleChain *c, unsigned stage, int rc)
{
    if (stage != c->stage || stage >= HLE_CHAIN_STAGES) rc = -1;
    else c->stage++;
    if (rc < 0) {
        if (!c->failed_mask) { c->failed_stage = stage; c->failed_rc = rc; }
        c->failed_mask |= stage < HLE_CHAIN_STAGES ? 1u << stage : 0x80000000u;
        c->failed = 1;
        return -1;
    }
    return 0;
}
int hle_chain_finish(HleChain *c, int eligible, const HleChainOps *ops)
{
    if (!eligible || !c->seen) return 0;
    if (c->attempted) return -1;
    c->attempted = 1;
    if (c->invalid || c->failed || c->stage != HLE_CHAIN_STAGES) {
        static const char *const name[] = {"save","audio","me","ge","workers","prof","release","files"};
        char why[192];
        snprintf(why,sizeof why,"configuration/teardown failed: invalid=%d failed_mask=%08x first_stage=%s(%u) rc=%08x completed=%u/%u",
                 c->invalid,(unsigned)c->failed_mask,c->failed_stage < HLE_CHAIN_STAGES ? name[c->failed_stage] : "order",
                 c->failed_stage,(unsigned)c->failed_rc,c->stage,HLE_CHAIN_STAGES);
        ops->error(why, -1); return -1;
    }
    if (!c->next[0]) { ops->xmb(); return 0; }
    int rc = ops->target(c->next, c->label, c->index + 1, c->count);
    if (rc < 0) { ops->error("target missing, corrupt or chain metadata mismatch", rc); return -1; }
    rc = ops->launch(c->next,c->label,c->index+1,c->count);
    ops->error("LoadExec unavailable or returned; chain stopped (no retry)", rc < 0 ? rc : -1);
    return -1;
}

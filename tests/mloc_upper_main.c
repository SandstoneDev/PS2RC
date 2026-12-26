/* Bounded, complete snapshots at an exact mfc0 exposure boundary, before ABI return.
 * Caller-dead context at an ABI-only return is intentionally not compared. Every
 * guest store in these programs is SQ and is instrumented by mloc_upper_trace.h.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "r5900_rt.h"
#include "upper_cases.h"
#include "unit_image.h"

#define WINDOW 0x10000u
#define MAX_STORES 8
typedef struct { uint32_t address; R5900Reg128 value; } Store;
typedef struct {
    R5900Ctx context;
    unsigned called, count;
    Store stores[MAX_STORES];
    uint8_t ram[WINDOW];
} Result;
static uint8_t allocation[RMB_GUARD + WINDOW + RMB_GUARD] __attribute__((aligned(16)));
static R5900Ctx context __attribute__((aligned(16)));
static Result observed, reference, control;
static uint32_t random_state;

#ifdef RMB_CHECK
void rmb_mismatch(uint32_t base, int32_t offset) { (void)base; (void)offset; exit(93); }
#endif

static uint32_t random_word(void)
{
    uint32_t x = random_state;
    x ^= x << 13; x ^= x >> 17; x ^= x << 5;
    return random_state = x;
}

void upper_record_store(uint32_t a, const R5900Reg128 *v)
{
    if (a >= WINDOW || observed.count == MAX_STORES) exit(90);
    Store *s = &observed.stores[observed.count++];
    s->address = a; s->value = *v;
}

void rt_fatal(R5900Ctx *c, const char *what, uint32_t pc, uint32_t value)
{
    (void)pc; (void)value;
    if (strcmp(what, "mfc0") || observed.called++) exit(91);
    observed.context = *c;
    observed.context.ram = NULL; /* The only host address in architectural context. */
    memcpy(observed.ram, c->ram, WINDOW);
}

static void run(void (*fn)(R5900Ctx *), unsigned seed, unsigned kind)
{
    uint8_t *ram = allocation + RMB_GUARD;
    random_state = 0x926b705du ^ (seed * 0x9e3779b9u);
    memset(&context, 0, sizeof context);
    memset(&observed, 0, sizeof observed);
    for (unsigned j = 0; j < WINDOW; j++) ram[j] = (uint8_t)random_word();
    memcpy(ram + IMAGE_BASE, unit_image, sizeof unit_image);
    for (unsigned r = 1; r < 32; r++)
        for (unsigned k = 0; k < 4; k++) context.r[r].w[k] = random_word();
    for (unsigned k = 0; k < 4; k++) { context.hi.w[k] = random_word(); context.lo.w[k] = random_word(); }
    for (unsigned r = 0; r < 32; r++) {
        context.fpr[r].u = random_word(); context.vu0.vi[r] = random_word();
        for (unsigned k = 0; k < 4; k++) context.vu0.vf[r].w[k] = random_word();
    }
    for (unsigned k = 0; k < 4; k++) context.vu0.acc.w[k] = random_word();
    context.acc.u = random_word(); context.fcr31 = random_word(); context.sa = random_word();
    context.ram = ram; context.ram_mask = WINDOW - 1;
    context.r[4].d[0] = 0x6000; context.r[5].d[0] = 0x7000;
    context.r[6].d[0] = kind == 2 ? 3 : seed & 1;
    context.r[29].d[0] = 0x9000; context.r[31].d[0] = 0x12345678;
    static const uint32_t edges[] = {0, 0xffffffffu, 0x80000000u, 0x7fffffffu,
                                    0x01234567u, 0x89abcdefu, 0x55555555u, 0xaaaaaaaau};
    if (seed < 8)
        for (unsigned k = 0; k < 8; k++) {
            uint32_t v = edges[(seed + k) & 7];
            memcpy(ram + 0x6000 + 4 * k, &v, 4);
        }
    fn(&context);
    if (observed.called != 1 || observed.count < 2) exit(92);
}

static int compare(const Result *a, const Result *b)
{
    if (a->called != b->called || memcmp(&a->context, &b->context, sizeof a->context)) return 1;
    if (memcmp(a->ram, b->ram, WINDOW)) return 2;
    if (a->count != b->count) return 3;
    if (memcmp(a->stores, b->stores, a->count * sizeof *a->stores)) return 4;
    return 0;
}

static int negative_controls(void)
{
    Result *bad = &control;
    *bad = reference; bad->context.r[8].w[2] ^= 1;
    if (compare(&reference, bad) != 1) return 1;
    *bad = reference; bad->ram[WINDOW - 1] ^= 1;
    if (compare(&reference, bad) != 2) return 2;
    *bad = reference; bad->count--;
    if (compare(&reference, bad) != 3) return 3;
    *bad = reference; Store temp = bad->stores[0]; bad->stores[0] = bad->stores[1]; bad->stores[1] = temp;
    if (compare(&reference, bad) != 4) return 4;
    return 0;
}

int main(void)
{
    unsigned compared = 0;
    for (unsigned seed = 0; seed < 64; seed++)
        for (unsigned i = 0; i < CASE_COUNT; i++) {
            run(ref_functions[i], seed, case_kind[i]); reference = observed;
            if (!seed && !i && negative_controls()) return 80;
            run(base_functions[i], seed, case_kind[i]);
            int mismatch = compare(&reference, &observed);
            if (mismatch) { printf("BASE mismatch=%d seed=%u case=%u\n", mismatch, seed, i); return 10 + mismatch; }
            control = observed;
            run(upper_functions[i], seed, case_kind[i]);
            mismatch = compare(&reference, &observed);
            if (mismatch) { printf("UPPER mismatch=%d seed=%u case=%u\n", mismatch, seed, i); return 20 + mismatch; }
            mismatch = compare(&control, &observed);
            if (mismatch) return 30 + mismatch;
            compared++;
        }
    printf("UPPER_OK cases=%u seeds=64 compared=%u negatives=4\n", CASE_COUNT, compared);
    return 0;
}

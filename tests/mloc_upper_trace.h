/* Test-only SQ instrumentation. All generated guest writes in this fixture are SQ. */
#include "r5900_rt.h"
void upper_record_store(uint32_t address, const R5900Reg128 *value);
static inline void upper_rt_sq(R5900Ctx *c, uint32_t a, const R5900Reg128 *v)
{ upper_record_store(a & ~15u, v); rt_sq(c, a, v); }
static inline void upper_rm_sq(R5900Mem m, uint32_t a, const R5900Reg128 *v)
{ upper_record_store(a & ~15u, v); rm_sq(m, a, v); }
static inline void upper_rmb_sq(R5900Mem m, uint32_t b, int32_t o, const R5900Reg128 *v)
{ upper_record_store((b + (uint32_t)o) & ~15u, v); rmb_sq(m, b, o, v); }
#define rt_sq upper_rt_sq
#define rm_sq upper_rm_sq
#define rmb_sq upper_rmb_sq

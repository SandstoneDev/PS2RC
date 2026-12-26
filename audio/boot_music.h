/* Output-only resident boot-music snapshot. No driver callbacks, mutable shared RAM or guest clock. */
#ifndef PS2RC_BOOT_MUSIC_H
#define PS2RC_BOOT_MUSIC_H
#include <stdint.h>
#include <string.h>
#include "spu2_lite.h"
typedef struct { Spu2 e; uint64_t mask, frames44; uint32_t bytes; } BootMusic;
static inline uint16_t bm_gain_peak(uint16_t old,uint16_t value)
{
    if(value&0x8000u) return old;
    int32_t a=spu2_vol_fixed(old),b=spu2_vol_fixed(value);
    if(a<0) a=-a;
    if(b<0) b=-b;
    return b>a?value:old;
}
/* 0 valid resident snapshot, 1 no eligible voices yet, -1 invalid/unbounded source. */
static inline int bm_measure(const Spu2 *s, uint32_t cap, uint32_t *bytes, uint64_t *mask)
{
    uint32_t high=0, count=0; uint64_t voices=0;
    if (!s || !s->ram || cap>SPU2_RAM_SIZE) return -1;
    for (unsigned i=0;i<SPU2_VOICES;i++) {
        const Spu2Voice *v=&s->v[i];
        if (v->phase>=SPU2_ENV_RELEASE) continue;
        if (++count>2 || !v->pitch || v->ssa<0x5010u || (v->ssa&15u)) return -1;
        uint32_t at=v->ssa, end=0; uint8_t flags=0;
        while (at<=cap && cap-at>=16u) {
            flags=s->ram[at+1u];at+=16u;
            if (flags&1u) {end=at;break;}
        }
        if (!end || v->blk<v->ssa || v->blk>=end || (v->blk&15u)) return -1;
        if(v->flags!=s->ram[v->blk+1u] || v->idx>=28u) return -1;
        uint32_t loop=v->lsa&~15u;
        if (v->lsa>=SPU2_RAM_SIZE || (loop!=0x5000u && (loop<v->ssa || loop>=end))) return -1;
        if (end>high) high=end;
        voices|=(uint64_t)1u<<i;
    }
    if (!count) return 1;
    if (high<0x5010u) high=0x5010u; /* silent parked loop is also owned */
    if (high>cap) return -1;
    *bytes=high;*mask=voices;return 0;
}
static inline int bm_capture(BootMusic *b,const Spu2 *s,uint8_t *ram,uint32_t cap)
{
    uint32_t bytes=0;uint64_t mask=0;
    int rc=bm_measure(s,cap,&bytes,&mask);if(rc) return rc;
    if(!ram) return -1;
    memcpy(ram,s->ram,bytes);memcpy(&b->e,s,sizeof b->e);
    b->mask=mask;b->bytes=bytes;b->frames44=0;b->e.ram=ram;
    b->e.timer_cb=0;b->e.timer_user=0;b->e.timer_period=0;b->e.timer_count=0;
    b->e.sink=0;b->e.sink_user=0;b->e.tap=0;b->e.tap_user=0;
    b->e.irq_enable=0;b->e.irq_latched=0;b->e.x_state_only=0;
    for(unsigned i=0;i<SPU2_VOICES;i++) if(!(mask>>i&1u)) {
        memset(&b->e.v[i],0,sizeof b->e.v[i]);
        b->e.v[i].phase=SPU2_ENV_STOPPED;
        b->e.v[i].ssa=b->e.v[i].lsa=b->e.v[i].blk=0x5000u;
        b->e.v[i].flags=7;
    }
    return 0;
}
static inline void bm_render(BootMusic *b,int16_t *out,uint32_t frames)
{
    spu2_render(&b->e,out,frames,44100);b->frames44+=frames;
}
#endif

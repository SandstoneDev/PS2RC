#ifndef FAKE_NATIVE_KERNEL
#define FAKE_NATIVE_KERNEL
#include <stdint.h>
#include <stddef.h>
typedef int SceUID;
#define PSP_SMEM_High 1
SceUID sceKernelAllocPartitionMemory(int,const char*,int,unsigned,void*);
void *sceKernelGetBlockHeadAddr(SceUID);
int sceKernelFreePartitionMemory(SceUID);
uint64_t sceKernelGetSystemTimeWide(void);
int sceKernelDelayThread(unsigned);
#endif

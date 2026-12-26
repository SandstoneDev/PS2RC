#ifndef FAKE_GU_H
#define FAKE_GU_H
#define GU_DIRECT 0
#define GU_PSM_8888 3
#define GU_SCISSOR_TEST 1
#define GU_COLOR_BUFFER_BIT 1
#define GU_TRUE 1
int sceGuInit(void);
void sceGuTerm(void);
int sceGuStart(int,void*);
int sceGuFinish(void);
int sceGuSync(int,int);
void sceGuDrawBuffer(int,void*,int);
void sceGuDispBuffer(int,int,void*,int);
void sceGuOffset(unsigned,unsigned);
void sceGuViewport(int,int,int,int);
void sceGuScissor(int,int,int,int);
void sceGuEnable(int);
void sceGuClearColor(unsigned);
void sceGuClear(int);
int sceGuDisplay(int);
void *sceGuSwapBuffers(void);
#endif

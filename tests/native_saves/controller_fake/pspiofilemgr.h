#ifndef FAKE_NATIVE_IO
#define FAKE_NATIVE_IO
#include "pspkernel.h"
#include <fcntl.h>
#include <stdint.h>
#include <sys/stat.h>
typedef struct {unsigned short year,month,day,hour,minute,second;unsigned microsecond;} ScePspDateTime;
typedef struct {unsigned st_mode,st_attr;int64_t st_size;ScePspDateTime sce_st_ctime,sce_st_atime,sce_st_mtime;unsigned private_[6];} SceIoStat;
typedef struct {SceIoStat d_stat;char d_name[256];void*d_private;int dummy;} SceIoDirent;
#define PSP_O_RDONLY O_RDONLY
#define PSP_O_WRONLY O_WRONLY
#define PSP_O_RDWR O_RDWR
#define PSP_O_CREAT O_CREAT
#define PSP_O_EXCL O_EXCL
#define PSP_O_TRUNC O_TRUNC
#define FIO_S_ISDIR S_ISDIR
#define FIO_S_ISREG S_ISREG
int sceIoOpen(const char*,int,int);
int sceIoRead(int,void*,unsigned);
int sceIoWrite(int,const void*,unsigned);
int sceIoClose(int);
int sceIoSync(const char*,unsigned);
int sceIoGetstat(const char*,SceIoStat*);
int sceIoChstat(const char*,SceIoStat*,int);
int sceIoMkdir(const char*,int);
int sceIoDopen(const char*);
int sceIoDread(int,SceIoDirent*);
int sceIoDclose(int);
#endif

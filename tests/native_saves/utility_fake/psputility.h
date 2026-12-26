#ifndef FAKE_UTILITY_H
#define FAKE_UTILITY_H
typedef struct { unsigned size;int language,buttonSwap,graphicsThread,accessThread,fontThread,soundThread,result,reserved[4]; } pspUtilityDialogCommon;
typedef struct { char title[128],savedataTitle[128],detail[1024];unsigned char parentalLevel;unsigned char unknown[3]; } PspUtilitySavedataSFOParam;
typedef struct { void *buf;unsigned bufSize,size;int unknown; } PspUtilitySavedataFileData;
typedef struct { pspUtilityDialogCommon base;int mode,bind,overwrite;char gameName[13],reserved[3],saveName[20];char (*saveNameList)[20];char fileName[13],reserved1[3];void *dataBuf;unsigned dataBufSize,dataSize;PspUtilitySavedataSFOParam sfoParam;PspUtilitySavedataFileData icon0FileData,icon1FileData,pic1FileData,snd0FileData;void *newData;int focus,abortStatus;void *msFree,*msData,*utilityData;char key[16];unsigned secureVersion;int multiStatus;void *idList,*fileList,*sizeInfo; } SceUtilitySavedataParam;
enum {PSP_UTILITY_DIALOG_NONE,PSP_UTILITY_DIALOG_INIT,PSP_UTILITY_DIALOG_VISIBLE,PSP_UTILITY_DIALOG_QUIT,PSP_UTILITY_DIALOG_FINISHED};
enum {PSP_UTILITY_SAVEDATA_AUTOLOAD,PSP_UTILITY_SAVEDATA_AUTOSAVE};
#define PSP_SYSTEMPARAM_ID_INT_LANGUAGE 8
#define PSP_SYSTEMPARAM_ID_INT_BUTTON_SWAP 9
#define PSP_SYSTEMPARAM_LANGUAGE_ENGLISH 1
int sceUtilitySavedataGetStatus(void);
int sceUtilitySavedataInitStart(SceUtilitySavedataParam*);
int sceUtilitySavedataShutdownStart(void);
void sceUtilitySavedataUpdate(int);
int sceUtilityGetSystemParamInt(int,int*);
#endif

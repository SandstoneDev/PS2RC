#include "hle_bundle.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
static const char desc[]="schema=1\ngame_id=PS2RC%3AEXAMPLE\nstate_id=0123456789abcdef0123456789abcdef\ngame_name=P2RC12345678\nkey=00112233445566778899aabbccddeeff\ntitle=Own%20game\n";
static unsigned failures;
static void check(int ok,const char*name){printf("%s %s\n",ok?"PASS":"FAIL",name);if(!ok)failures++;}
static void*load(const char*name,size_t*n){FILE*f=fopen(name,"rb");assert(f);assert(!fseek(f,0,SEEK_END));long size=ftell(f);assert(size>=0&&size<=262144);rewind(f);void*p=malloc((size_t)size);assert(p);assert(fread(p,1,(size_t)size,f)==(size_t)size);assert(!fclose(f));*n=(size_t)size;return p;}
int main(int argc,char**argv){assert(argc>=2);HleBundle b;char out[512],d[4096];size_t n;void*map=load(argv[1],&n);
 check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",desc,strlen(desc),map,n)==0,"writer_wire_interop");
 check(hle_bundle_asset(&b,"disc/A",out,sizeof out)==0&&!strcmp(out,"disc0:/PSP_GAME/USRDIR/DATA/D0000002.BIN"),"exact_upper");
 check(hle_bundle_asset(&b,"disc/a",out,sizeof out)==0&&!strcmp(out,"disc0:/PSP_GAME/USRDIR/DATA/D0000003.BIN"),"exact_lower");
 check(hle_bundle_asset(&b,"DISC/A",out,sizeof out)<0,"folded_ambiguous");
 check(hle_bundle_asset(&b,"DISC/CAFE",out,sizeof out)==0,"folded_unique");
 check(hle_bundle_asset(&b,"disc/Caf\xc3\xa9",out,sizeof out)==0,"exact_utf8");
 check(hle_bundle_asset(&b,"../escape",out,sizeof out)<0&&hle_bundle_asset(&b,"disc0:/x",out,sizeof out)<0,"asset_traversal");
 check(hle_bundle_asset(&b,"absent",out,sizeof out)<0,"unknown_map_fails");
 check(hle_bundle_state(&b,"session.log",out,sizeof out)==0&&!strncmp(out,"ms0:/PSP/PS2RC/",14),"writable_ms0");
 check(hle_bundle_state(&b,"disc0:/evil",out,sizeof out)<0&&hle_bundle_state(&b,"../evil",out,sizeof out)<0,"write_escape");
 check(hle_bundle_asset(&b,"disc/A",out,3)<0,"truncation");
 check(hle_bundle_init(&b,"DISC0:/PSP_GAME/SYSDIR/EBOOT.BIN",0,0,0,0)<0,"uppercase_disc_requires_descriptor");
 check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",0,0,0,0)<0,"iso_descriptor_required");
 check(hle_bundle_init(&b,"ms0:/PSP/GAME/OLD/EBOOT.PBP",0,0,0,0)==0&&!b.enabled,"legacy_eboot_compatible");
 snprintf(d,sizeof d,"%sschema=1\n",desc);check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",d,strlen(d),map,n)<0,"descriptor_duplicate_key");
 snprintf(d,sizeof d,"%slegacy=ms0:/PSP/GAME/PS2RCevil/\n",desc);check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",d,strlen(d),map,n)<0,"legacy_exact_prefix");
 strcpy(d,desc);char*t=strstr(d,"title=");assert(t);strcpy(t,"title=%FF\n");check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",d,strlen(d),map,n)<0,"descriptor_utf8");
 snprintf(d,sizeof d,"%slegacy=ms0:/PSP/GAME/My%%20Game/\n",desc);
 check(hle_bundle_init(&b,"ms0:/PSP/GAME/My Game/EBOOT.PBP",d,strlen(d),0,0)==0,"renamed_own_eboot_legacy");
 check(hle_bundle_init(&b,"ms0:/PSP/GAME/Other Game/EBOOT.PBP",d,strlen(d),0,0)<0,"renamed_foreign_eboot_legacy_rejected");
 check(hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",d,strlen(d),map,n)<0,"iso_cannot_claim_custom_self_legacy");
 free(map);
 for(int i=2;i<argc;i++){map=load(argv[i],&n);int rc=hle_bundle_init(&b,"disc0:/PSP_GAME/SYSDIR/EBOOT.BIN",desc,strlen(desc),map,n);check(rc<0,argv[i]);free(map);}
 printf("PATH_REVIEW_FAILURES %u\n",failures);return failures?1:0;}

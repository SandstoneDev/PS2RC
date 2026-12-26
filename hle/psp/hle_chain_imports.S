/* Own weak user imports, public ARK API facts; no CFW SDK library/code linked. */
	.set noreorder
#include "pspimport.s"
	IMPORT_START "SystemCtrlForUser",0x40090000
	IMPORT_FUNC "SystemCtrlForUser",0xABA7F1B0,ps2rc_chain_loadexec_ms2
	IMPORT_FUNC "SystemCtrlForUser",0x1090A2E1,cw_sctrlHENGetVersion
	IMPORT_FUNC "SystemCtrlForUser",0x5328B431,cw_sctrlHENGetMinorVersion

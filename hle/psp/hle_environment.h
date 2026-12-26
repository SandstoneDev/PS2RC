/* Read-only environment evidence. */
#ifndef HLE_ENVIRONMENT_H
#define HLE_ENVIRONMENT_H
#include <stdint.h>
#include <stddef.h>
#include "hle_project_policy.h"
int hle_env_probe(int (*query)(const char *, unsigned *));
/* physical-psp audience only; this user-editable string is not device identity. */
int hle_env_nickname_blocked(int query_rc, const char *name, size_t capacity);
int hle_psp_is_emulator(void);
int hle_environment_is_blocked(void);
void hle_environment_gate(const char *dir);
#endif

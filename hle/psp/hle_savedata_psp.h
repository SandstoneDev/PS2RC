#ifndef HLE_SAVEDATA_PSP_H
#define HLE_SAVEDATA_PSP_H

/* Synchronous single-owner native transport. The caller must stop all guest/audio/ME/GE/workers, release the
   volatile partition and reserve utility memory. Do not call on an audio or exit-callback thread. This function
   owns GU while running; initialize the game renderer afresh after it returns.

   data/icon remain pinned and immutable through return (LOAD writes data). capacity is allocation size;
   SAVE takes the real input length from *actual; LOAD replaces *actual only on success. The caller validates
   the returned container before exposing guest state. A cancel request before start prevents IO; after start
   it requests exit while the operation drains normally. It cannot undo a completed physical save.

   0 = SDK operation succeeded, <0 = raw SDK error or local failure below. No timeout releases live parameters:
   after an active SDK error the operation stays owned and pumps until NONE. */
enum {
    HLE_SAVEDATA_BAD_ARGUMENT = -1,
    HLE_SAVEDATA_BUSY = -2,
    HLE_SAVEDATA_BAD_LENGTH = -3,
    HLE_SAVEDATA_CANCELLED = -4
};
int hle_savedata_run(int save, const char *game_name, const char *slot,
                     const unsigned char key[16], const char *title,
                     void *data, unsigned capacity, unsigned *actual,
                     const void *icon, unsigned icon_bytes, int (*cancel)(void));
#endif

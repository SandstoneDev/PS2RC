# Game pack SLUS-20946 version 3.00 (NTSC)

The per-game part the converter needs for this disc: addresses, sizes, settings and the PSP modules written for the
port. No game data. Boot program: SLUS_209.46, 5,684,592 bytes, SHA-256
84d4980a1253c5490ebbd039ef17384af875de75636a21f3451951093e8fc789. The converter refuses any other file.

- **Language**: the disc has English text only.
- **Saves**: normal PSP save data. Saves of the PAL disc (SLES-52541) are not expected to work with this version.
- **Controls and settings**: the same as described in the repository's README and in `ps2rc.cfg`.
- **Frame cap** (`fps_cap`): 60, 30, 20 and 15 are fractions of the game's 60 Hz; 25 selects 50 Hz.

## Speed switches

The port's speed work was measured on a real PSP with this version. Every switch keeps the game's results the same; 0 in
`ps2rc_dev.cfg` turns one off (all are on by default):

| Key | What |
|---|---|
| `x_skip3b1` | leaves out a list that only the PS2 renderer uses |
| `x_scrfast` | short path of the script command handler |
| `x_col109` | short form of the collision program of the vector unit |
| `x_sprdma`, `x_sprram` | animation update without the scratchpad transfers |
| `w3d_me_lit`, `x_mejob` | lighting on the second processor |
| `w3d_lmmemo` | light set-up reused while nothing changed |
| `audio_batch`, `audio_fast107`, `audio_chunk` | faster sound mixing |

The first five are edits of functions translated from your own disc; `guest_opt.toml` lists them.

Third-party notices: [NOTICE.md](NOTICE.md).

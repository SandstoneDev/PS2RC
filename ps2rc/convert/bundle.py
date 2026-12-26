"""Stable native-save identities and the version1 bootstrap descriptor.

Identity depends on the selected disc/pack, never on output format, title or build.
The full canonical identity remains in the converter manifest; the bounded game_id
is its collision-resistant digest for the native container's 63-byte limit.
"""
import hashlib
import re
from urllib.parse import quote


def identity(pack, serial, version, boot_sha256):
    serial = "" if serial is None else serial
    if not all(isinstance(x, str) and x and "\0" not in x and "\n" not in x
               for x in (pack, version, boot_sha256)) or not isinstance(serial, str) or any(c in serial for c in ("\0", "\n", "\r")):
        raise ValueError("invalid native bundle identity")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", boot_sha256):
        raise ValueError("invalid boot program SHA256")
    canonical = ":".join((pack, serial, version, boot_sha256.lower()))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {"canonical": canonical, "game_id": "PS2RC:" + digest[:56], "state_id": digest[:32],
            "game_name": "P2RC" + digest[:8].upper(),
            "key": hashlib.sha256(("PS2RC/native-save/v1:" + canonical).encode("utf-8")).hexdigest()[:32]}


def descriptor(info, title, legacy=None, *, self_legacy=False):
    if not isinstance(title, str) or not title or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValueError("invalid native bundle title")
    try:
        if len(title.encode("utf-8")) > 127:
            raise ValueError("native bundle title exceeds 127 UTF-8 bytes")
    except UnicodeError as e:
        raise ValueError("invalid native bundle title UTF-8") from e
    fields = [("schema", "1"), ("game_id", quote(info["game_id"], safe="")),
              ("state_id", info["state_id"]), ("game_name", info["game_name"]),
              ("key", info["key"]), ("title", quote(title, safe=""))]
    if legacy:
        prefix = "ms0:/PSP/GAME/" if self_legacy else "ms0:/PSP/GAME/PS2RC_"
        if (not isinstance(legacy, str) or not legacy.startswith(prefix) or
                any(ord(c) < 32 or ord(c) == 127 or c == "\\" for c in legacy)):
            raise ValueError("invalid explicit legacy locator")
        base = legacy[:-1] if legacy.endswith("/") else legacy
        if self_legacy and (not base[len("ms0:/PSP/GAME/"):] or "/" in base[len("ms0:/PSP/GAME/"):]):
            raise ValueError("self legacy locator must be a direct GAME child")
        if any(p in ("", ".", "..") or ":" in p for p in base[5:].split("/")):
            raise ValueError("invalid explicit legacy locator path")
        legacy = base + "/"
        try:
            if len(legacy.encode("utf-8")) > 255:
                raise ValueError("explicit legacy locator exceeds 255 UTF-8 bytes")
        except UnicodeError as e:
            raise ValueError("invalid explicit legacy locator UTF-8") from e
        fields.append(("legacy", quote(legacy, safe="")))
    return ("\n".join(k + "=" + v for k, v in fields) + "\n").encode("ascii")

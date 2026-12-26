"""Make assets/physical_guard_assets.h: the one line of the refusal screen as a bitmap.

The text uses original PS2RC 5x7 glyphs (PS2RC licence) with integer scaling; no picture and no font file is read.

    python tools/dev/physical_guard_assets.py --output assets/physical_guard_assets.h
"""
import argparse
from pathlib import Path

# Original simple 5x7 ASCII glyph drawings. Each number is one five-bit row,
# with the leftmost pixel in bit 4. PS2RC licence; no external typeface data.
GLYPHS = {
    "A": (14,17,17,31,17,17,17), "B": (30,17,17,30,17,17,30),
    "C": (14,17,16,16,16,17,14), "D": (28,18,17,17,17,18,28),
    "E": (31,16,16,30,16,16,31), "F": (31,16,16,30,16,16,16),
    "G": (14,17,16,23,17,17,15), "H": (17,17,17,31,17,17,17),
    "I": (31,4,4,4,4,4,31), "J": (7,2,2,2,18,18,12),
    "K": (17,18,20,24,20,18,17), "L": (16,16,16,16,16,16,31),
    "M": (17,27,21,21,17,17,17), "N": (17,25,25,21,19,19,17),
    "O": (14,17,17,17,17,17,14), "P": (30,17,17,30,16,16,16),
    "Q": (14,17,17,17,21,18,13), "R": (30,17,17,30,20,18,17),
    "S": (15,16,16,14,1,1,30), "T": (31,4,4,4,4,4,4),
    "U": (17,17,17,17,17,17,14), "V": (17,17,17,17,17,10,4),
    "W": (17,17,17,21,21,27,17), "X": (17,17,10,4,10,17,17),
    "Y": (17,17,10,4,4,4,4), "Z": (31,1,2,4,8,16,31),
    " ": (0,0,0,0,0,0,0), ".": (0,0,0,0,0,6,6),
    "?": (14,17,1,2,4,0,4),
}
WARNING, SCALE = "FOR REAL PSP CONSOLES ONLY.", 2


def bitmap_text(text, scale):
    if not text or not isinstance(scale, int) or scale < 1:
        raise ValueError("bitmap text needs nonempty text and a positive integer scale")
    if any(c not in GLYPHS for c in text):
        raise ValueError("unsupported bitmap glyph")
    width, height = (len(text)*6-1)*scale, 7*scale
    if width > 460 or height > 80:
        raise ValueError("guard text does not fit")
    alpha = bytearray(width*height)
    for i, char in enumerate(text):
        for y, row in enumerate(GLYPHS[char]):
            for x in range(5):
                if not (row & (1 << (4-x))): continue
                ox, oy = (i*6+x)*scale, y*scale
                for dy in range(scale):
                    start = (oy+dy)*width+ox
                    alpha[start:start+scale] = bytes([255])*scale
    return width, height, bytes(alpha)


def array(name, data):
    rows = [", ".join("0x%02x" % b for b in data[i:i+24]) for i in range(0, len(data), 24)]
    return "static const unsigned char %s[%d] = {\n%s\n};\n" % (name, len(data), ",\n".join(rows))


def package(output):
    w, h, alpha = bitmap_text(WARNING, SCALE)
    result = ["/* Generated guard assets; original PS2RC 5x7 bitmap glyphs, PS2RC licence. */\n",
              '#define HLE_GUARD_SOURCE_SHA256 "text-only"\n',
              '#define HLE_GUARD_BITMAP_FONT "PS2RC original 5x7"\n',
              "#define HLE_GUARD_WARNING_W %d\n#define HLE_GUARD_WARNING_H %d\n" % (w, h),
              array("hle_guard_warning", alpha)]
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_text("".join(result), encoding="ascii", newline="\n")
    return {"font": "PS2RC original 5x7", "text": WARNING, "width": w, "height": h}


if __name__ == "__main__":
    import json
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", required=True)
    print(json.dumps(package(ap.parse_args().output), sort_keys=True))

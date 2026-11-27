"""Tiny 3x5 pixel font used for numbers on the LED matrices."""

GLYPHS = {
    "0": ["111", "101", "101", "101", "111"],
    "1": ["1", "1", "1", "1", "1"],            # narrow so "100" fits in 9 px
    "2": ["111", "001", "111", "100", "111"],
    "3": ["111", "001", "111", "001", "111"],
    "4": ["101", "101", "111", "001", "001"],
    "5": ["111", "100", "111", "001", "111"],
    "6": ["111", "100", "111", "101", "111"],
    "7": ["111", "001", "001", "001", "001"],
    "8": ["111", "101", "111", "101", "111"],
    "9": ["111", "101", "111", "001", "111"],
    "%": ["101", "001", "010", "100", "101"],
    "-": ["000", "000", "111", "000", "000"],
    ":": ["0", "1", "0", "1", "0"],
    "X": ["101", "101", "010", "101", "101"],
    "C": ["111", "100", "100", "100", "111"],
    " ": ["0", "0", "0", "0", "0"],
}

# Wide '1' used for the large identification digits.
WIDE = dict(GLYPHS)
WIDE["1"] = ["010", "110", "010", "010", "111"]

GLYPH_H = 5


def text_width(text, glyphs=GLYPHS):
    w = 0
    for i, ch in enumerate(text):
        g = glyphs.get(ch, glyphs[" "])
        w += len(g[0]) + (1 if i else 0)
    return w


def draw_text(img, text, x, y, level, mode="set", scale=1, glyphs=GLYPHS):
    """Draw text into a 2-D numpy array (rows, cols).

    mode "set": lit pixels are set to `level`.
    mode "invert": lit pixels become dark where the underlying pixel is bright,
    and `level` elsewhere, so numbers stay legible on top of bars.
    """
    h, w = img.shape
    cx = x
    for ch in text:
        g = glyphs.get(ch, glyphs[" "])
        gw = len(g[0])
        for r, row in enumerate(g):
            for c, bit in enumerate(row):
                if bit != "1":
                    continue
                for sy in range(scale):
                    for sx in range(scale):
                        py = y + r * scale + sy
                        px = cx + c * scale + sx
                        if 0 <= py < h and 0 <= px < w:
                            if mode == "invert":
                                img[py, px] = 0 if img[py, px] > level * 0.4 else level
                            else:
                                img[py, px] = level
        cx += (gw + 1) * scale
    return cx

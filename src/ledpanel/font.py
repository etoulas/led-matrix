"""Built-in 3x5 pixel font. No files, no Pillow: works on every backend.

Uppercase only (lowercase is drawn as uppercase), plus Ä Ö Ü. Use `scale` for bigger text.
For other sizes use a BDF font from ctx.fonts_dir with rgbmatrix.graphics.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

Color = Tuple[int, int, int]

GLYPH_W = 3
GLYPH_H = 5

_GLYPHS_SRC = {
    "A": ".#. #.# ### #.# #.#",
    "B": "##. #.# ##. #.# ##.",
    "C": ".## #.. #.. #.. .##",
    "D": "##. #.# #.# #.# ##.",
    "E": "### #.. ##. #.. ###",
    "F": "### #.. ##. #.. #..",
    "G": ".## #.. #.# #.# .##",
    "H": "#.# #.# ### #.# #.#",
    "I": "### .#. .#. .#. ###",
    "J": "..# ..# ..# #.# .#.",
    "K": "#.# #.# ##. #.# #.#",
    "L": "#.. #.. #.. #.. ###",
    "M": "#.# ### ### #.# #.#",
    "N": "##. #.# #.# #.# #.#",
    "O": ".#. #.# #.# #.# .#.",
    "P": "##. #.# ##. #.. #..",
    "Q": ".#. #.# #.# ##. .##",
    "R": "##. #.# ##. #.# #.#",
    "S": ".## #.. .#. ..# ##.",
    "T": "### .#. .#. .#. .#.",
    "U": "#.# #.# #.# #.# ###",
    "V": "#.# #.# #.# #.# .#.",
    "W": "#.# #.# ### ### #.#",
    "X": "#.# #.# .#. #.# #.#",
    "Y": "#.# #.# .#. .#. .#.",
    "Z": "### ..# .#. #.. ###",
    "0": "### #.# #.# #.# ###",
    "1": ".#. ##. .#. .#. ###",
    "2": "##. ..# .#. #.. ###",
    "3": "##. ..# .#. ..# ##.",
    "4": "#.# #.# ### ..# ..#",
    "5": "### #.. ##. ..# ##.",
    "6": ".## #.. ### #.# ###",
    "7": "### ..# .#. .#. .#.",
    "8": "### #.# ### #.# ###",
    "9": "### #.# ### ..# ##.",
    " ": "... ... ... ... ...",
    ".": "... ... ... ... .#.",
    ",": "... ... ... .#. #..",
    ":": "... .#. ... .#. ...",
    "!": ".#. .#. .#. ... .#.",
    "?": "##. ..# .#. ... .#.",
    "-": "... ... ### ... ...",
    "+": "... .#. ### .#. ...",
    "/": "..# ..# .#. #.. #..",
    "'": ".#. .#. ... ... ...",
    "%": "#.# ..# .#. #.. #.#",
    "°": ".#. #.# .#. ... ...",
    "Ä": "#.# ... ### #.# #.#",  # umlauts: two dots over a shortened letter
    "Ö": "#.# ... ### #.# ###",
    "Ü": "#.# ... #.# #.# ###",
}


def _compile(src: str) -> List[Tuple[int, int]]:
    rows = src.split()
    assert len(rows) == GLYPH_H and all(len(r) == GLYPH_W for r in rows), src
    return [(x, y) for y, row in enumerate(rows) for x, c in enumerate(row) if c == "#"]


GLYPHS: Dict[str, List[Tuple[int, int]]] = {ch: _compile(s) for ch, s in _GLYPHS_SRC.items()}


def text_width(text: str, scale: int = 1, spacing: int = 1) -> int:
    if not text:
        return 0
    return len(text) * (GLYPH_W + spacing) * scale - spacing * scale


def draw_text(
    canvas: Any, x: int, y: int, text: str, color: Color, scale: int = 1, spacing: int = 1
) -> int:
    """Draw `text` with its top-left corner at (x, y). Returns the drawn width.
    Pixels outside the canvas are skipped."""
    r, g, b = color
    w, h = canvas.width, canvas.height
    cx = x
    for ch in text.upper():
        for gx, gy in GLYPHS.get(ch, GLYPHS["?"]):
            for dy in range(scale):
                py = y + gy * scale + dy
                if not 0 <= py < h:
                    continue
                for dx in range(scale):
                    px = cx + gx * scale + dx
                    if 0 <= px < w:
                        canvas.SetPixel(px, py, r, g, b)
        cx += (GLYPH_W + spacing) * scale
    return text_width(text, scale, spacing)

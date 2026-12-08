"""Matrix backends: real hardware, RGBMatrixEmulator, or an in-memory headless canvas.

All three expose the same subset of the hzeller API that plugins may use:
canvas.SetPixel / Fill / Clear / SetImage / width / height, and
matrix.CreateFrameCanvas / SwapOnVSync / Clear / brightness.
"""

from __future__ import annotations

import logging
from typing import Any, List, Optional, Tuple

from ledpanel.config import MatrixConfig

log = logging.getLogger(__name__)

BACKENDS = ("auto", "hardware", "emulator", "headless")


class HeadlessCanvas:
    """Pure-Python stand-in for a FrameCanvas. Used by tests and --backend headless."""

    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.pixels: List[List[Tuple[int, int, int]]] = [[(0, 0, 0)] * width for _ in range(height)]

    def SetPixel(self, x: int, y: int, r: int, g: int, b: int) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.pixels[y][x] = (int(r), int(g), int(b))

    def Fill(self, r: int, g: int, b: int) -> None:
        self.pixels = [[(int(r), int(g), int(b))] * self.width for _ in range(self.height)]

    def Clear(self) -> None:
        self.Fill(0, 0, 0)

    def SetImage(
        self, image: Any, offset_x: int = 0, offset_y: int = 0, unsafe: bool = True
    ) -> None:
        if image.mode != "RGB":
            raise Exception("Currently, only RGB mode is supported for SetImage().")
        w, h = image.size
        for y in range(h):
            for x in range(w):
                self.SetPixel(x + offset_x, y + offset_y, *image.getpixel((x, y)))

    def lit(self) -> int:
        """Number of non-black pixels (test helper)."""
        return sum(1 for row in self.pixels for p in row if p != (0, 0, 0))


class HeadlessMatrix(HeadlessCanvas):
    def __init__(self, width: int, height: int) -> None:
        super().__init__(width, height)
        self.brightness = 100
        self.swaps = 0

    def CreateFrameCanvas(self) -> HeadlessCanvas:
        return HeadlessCanvas(self.width, self.height)

    def SwapOnVSync(self, canvas: HeadlessCanvas, framerate_fraction: int = 1) -> HeadlessCanvas:
        self.swaps += 1
        self.pixels = canvas.pixels
        return HeadlessCanvas(self.width, self.height)


class Backend:
    def __init__(self, name: str, matrix_cls: Any = None, options_cls: Any = None) -> None:
        self.name = name
        self._matrix_cls = matrix_cls
        self._options_cls = options_cls

    @property
    def is_hardware(self) -> bool:
        return self.name == "hardware"

    def create_matrix(self, cfg: MatrixConfig) -> Any:
        """Create the matrix. On hardware this needs root and then DROPS privileges
        to the 'daemon' user: load every file you need before calling this."""
        if self.name == "headless":
            return HeadlessMatrix(cfg.cols * cfg.chain_length, cfg.rows * cfg.parallel)
        options = self._options_cls()
        cfg.apply_to(options)
        return self._matrix_cls(options=options)


def _try_hardware() -> Optional[Backend]:
    try:
        from rgbmatrix import RGBMatrix, RGBMatrixOptions  # ty: ignore[import-not-found]
    except ImportError:
        return None
    return Backend("hardware", RGBMatrix, RGBMatrixOptions)


def _try_emulator() -> Optional[Backend]:
    try:
        from RGBMatrixEmulator import RGBMatrix, RGBMatrixOptions
    except ImportError:
        return None
    return Backend("emulator", RGBMatrix, RGBMatrixOptions)


def load_backend(name: str = "auto") -> Backend:
    if name == "headless":
        return Backend("headless")
    if name in ("auto", "hardware"):
        backend = _try_hardware()
        if backend:
            return backend
        if name == "hardware":
            raise RuntimeError(
                "rgbmatrix not importable. On the Pi run './deploy.sh bootstrap' once "
                "to copy the prebuilt bindings into ~/led-app/vendor."
            )
    backend = _try_emulator()
    if backend:
        return backend
    if name == "emulator":
        raise RuntimeError("RGBMatrixEmulator not installed (uv sync installs it).")
    log.warning("neither rgbmatrix nor RGBMatrixEmulator found: using headless backend")
    return Backend("headless")

"""Draws the app icon in all its formats: python packaging/make_icon.py

Sound bars in the shape of a play button. Small sizes are drawn separately, on whole
pixels and with fewer bars, because a shrunken icon would be a blur.
"""

from io import BytesIO
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QBuffer, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPen

ROOT = Path(__file__).parents[1]
ASSETS = ROOT / "src/yt2mp3/assets"
# size -> margin, corner radius, left edge, width and gap of the bars, their heights
SMALL = {
    16: (1, 3, 5, 2, 1, (10, 6, 2)),
    32: (2, 7, 8, 3, 2, (18, 14, 8, 4)),
    48: (3, 10, 11, 4, 2, (26, 20, 16, 10, 4)),
}
LARGE = (100, 186, 300, 47, 31, (500, 412, 323, 235, 147, 58))  # on a 1024 grid


def draw(size: int) -> Image.Image:
    margin, radius, left, width, gap, heights = SMALL.get(size, LARGE)
    grid = size if size in SMALL else 1024
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / grid, size / grid)

    box = QRectF(margin, margin, grid - 2 * margin, grid - 2 * margin)
    background = QLinearGradient(box.topLeft(), box.bottomRight())
    background.setColorAt(0, QColor("#332e4d"))
    background.setColorAt(1, QColor("#161420"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(background)
    p.drawRoundedRect(box, radius, radius)
    # A light edge, so the icon doesn't disappear on a dark background.
    line = max(6, 1024 / size) * grid / 1024
    inner = box.adjusted(line / 2, line / 2, -line / 2, -line / 2)
    p.setPen(QPen(QColor(255, 255, 255, 60), line))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(inner, radius - line / 2, radius - line / 2)

    right = left + len(heights) * (width + gap) - gap
    colours = QLinearGradient(left, 0, right, 0)
    for place, colour in ((0, "#9a70ff"), (0.5, "#f5509f"), (1, "#ffa850")):
        colours.setColorAt(place, QColor(colour))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(colours)
    for number, height in enumerate(heights):
        bar = QRectF(left + number * (width + gap), (grid - height) / 2, width, height)
        round_ = width / 2 if size > 16 else 0
        p.drawRoundedRect(bar, round_, round_)
    p.end()

    buffer = QBuffer()
    buffer.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return Image.open(BytesIO(buffer.data().data()))


def main():
    images = {size: draw(size) for size in (16, 32, 48, 64, 128, 256, 512, 1024)}
    images[1024].save(ASSETS / "icon.png")
    for size in SMALL:
        images[size].save(ASSETS / f"icon-{size}.png")
    windows = [images[size] for size in (256, 128, 64, 48, 32, 16)]
    windows[0].save(
        ROOT / "packaging/icon.ico", sizes=[image.size for image in windows],
        append_images=windows[1:],
    )
    images[1024].save(
        ROOT / "packaging/icon.icns",
        append_images=[images[size] for size in (32, 64, 128, 256, 512)],
    )


if __name__ == "__main__":
    main()

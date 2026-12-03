"""Conservative black/blank appearance detection; not a live-feed health test."""
import json

from PIL import Image, ImageChops, ImageStat

from app.recognition_models import RecognitionCheck


def local_signal_check(image: Image.Image) -> RecognitionCheck | None:
    if image.width < 64 or image.height < 64:
        return None
    sample = image.convert("RGB")
    sample.thumbnail((512, 512), Image.Resampling.BOX)
    if min(sample.size) < 8:
        return None
    background = tuple(ImageStat.Stat(sample).median)
    difference = ImageChops.difference(sample, Image.new("RGB", sample.size, background))
    red, green, blue = difference.split()
    distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    histogram = distance.histogram()
    uniform_fraction = sum(histogram[:13]) / (sample.width * sample.height)
    uniform_tiles = 0
    for row in range(8):
        for column in range(8):
            tile = distance.crop((
                column * sample.width // 8, row * sample.height // 8,
                (column + 1) * sample.width // 8, (row + 1) * sample.height // 8,
            ))
            if sum(tile.histogram()[:13]) / (tile.width * tile.height) >= 0.9:
                uniform_tiles += 1
    if uniform_fraction < 0.97 or uniform_tiles < 60:
        return None
    return RecognitionCheck(
        category="signal", status="flagged",
        explanation=json.dumps({
            "source": "local-pixels-v1",
            "reason": "black" if max(background) <= 20 else "blank",
            "uniform_fraction": round(uniform_fraction, 4), "uniform_tiles": uniform_tiles,
        }, separators=(",", ":")),
    )

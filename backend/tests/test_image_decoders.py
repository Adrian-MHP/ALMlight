"""Only the accepted image decoders are tried on bytes a person supplied (PNG, JPEG, GIF, WebP): a file of another
format is not opened by Pillow's other readers, whatever its name or content type says."""

import io

import pytest
from PIL import Image, UnidentifiedImageError

from almlight.modules.images import service as images
from almlight.modules.io import rich_render


def picture(fmt: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (8, 6), (200, 30, 30)).save(out, fmt)
    return out.getvalue()


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "GIF", "WEBP"])
def test_the_accepted_formats_are_read(fmt):
    content_type, width, height = images.inspect_image(picture(fmt))
    assert content_type == images.FORMATS[fmt] and (width, height) == (8, 6)
    assert rich_render._image_info(picture(fmt))[:2] == (8, 6)


@pytest.mark.parametrize("fmt", ["BMP", "TIFF", "ICO", "PPM"])
def test_other_formats_are_refused_before_a_reader_is_tried(fmt, monkeypatch):
    data = picture(fmt)
    with pytest.raises(images.UnsupportedMedia):
        images.inspect_image(data)
    with pytest.raises(UnidentifiedImageError):
        rich_render._image_info(data)
    with pytest.raises(UnidentifiedImageError):
        rich_render._office_image(data)


def test_every_open_names_its_formats(monkeypatch):
    seen = []
    real = Image.open

    def spy(fp, mode="r", formats=None):
        seen.append(formats)
        return real(fp, mode, formats)

    monkeypatch.setattr(Image, "open", spy)
    images.inspect_image(picture("PNG"))
    rich_render._image_info(picture("PNG"))
    rich_render._office_image(picture("WEBP"))
    assert seen and all(f is not None and set(f) == set(images.FORMATS) for f in seen)

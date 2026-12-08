"""Run with Blender 4.5 LTS on 64-bit Windows.

blender --background --factory-startup --python-exit-code 1 --python tests/texture_png_export.py
"""

from math import isclose
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import bpy

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from DSTS_Unified.src.geom import export_image_as_dds, export_image_as_png


def assert_png_export(image, output):
    pixels = tuple(image.pixels[:])
    state = image.filepath_raw, image.colorspace_settings.name, image.alpha_mode
    image_names = set(bpy.data.images.keys())
    export_image_as_png(image, output)
    assert set(bpy.data.images.keys()) == image_names
    assert (image.filepath_raw, image.colorspace_settings.name, image.alpha_mode) == state
    assert tuple(image.pixels[:]) == pixels

    decoded = bpy.data.images.load(str(output), check_existing=False)
    decoded.colorspace_settings.name = image.colorspace_settings.name
    decoded.alpha_mode = image.alpha_mode
    assert tuple(decoded.size) == tuple(image.size)
    assert all(isclose(original, saved, abs_tol=1 / 255) for original, saved in zip(pixels, decoded.pixels[:]))
    bpy.data.images.remove(decoded)


with TemporaryDirectory() as directory:
    path = Path(directory)
    texture = bpy.data.images.new('Packed mask fixture', width=2, height=2, alpha=True)
    texture.alpha_mode = 'CHANNEL_PACKED'
    texture.pixels[:] = (0.25, 0.5, 0.75, 0.67) * 4
    assert_png_export(texture, path / 'generated.png')

    source = path / 'mask.dds'
    export_image_as_dds(texture, source)
    original_bytes = source.read_bytes()
    dds = bpy.data.images.load(str(source), check_existing=False)
    dds.alpha_mode = 'CHANNEL_PACKED'
    assert_png_export(dds, path / 'unmodified.png')

    dds.pixels[:4] = (0.75, 0.4, 0.25, 0.5)
    assert dds.is_dirty
    assert_png_export(dds, path / 'edited.png')
    assert source.read_bytes() == original_bytes

print('DSTS PNG export preserves original datablocks, channel alpha, and pixel edits')

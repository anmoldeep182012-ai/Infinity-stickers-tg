import json
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw
import pytest

from media import ConversionError, convert, probe


def test_static_preserves_shape_and_alpha(tmp_path):
    source = tmp_path / 'input.png'
    image = Image.new('RGBA', (800, 400))
    ImageDraw.Draw(image).rectangle((200, 100, 600, 300), fill='red')
    image.save(source)
    result = convert(source, tmp_path)
    assert result.format == 'static'
    with Image.open(result.path) as output:
        assert output.size == (512, 256)
        assert output.getpixel((0, 0))[3] == 0
        assert output.getpixel((256, 128))[:3] == (255, 0, 0)
    assert result.path.stat().st_size <= 512 * 1024


def test_gif_is_vp9_without_audio(tmp_path):
    source = tmp_path / 'input.gif'
    frames = [Image.new('RGBA', (80, 60), color) for color in ('red', 'blue', 'green')]
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=100, loop=0)
    result = convert(source, tmp_path)
    info = probe(result.path)
    stream = info['streams'][0]
    assert result.format == 'video'
    assert stream['codec_name'] == 'vp9'
    assert (stream['width'], stream['height']) == (512, 384)
    assert len(info['streams']) == 1
    assert float(info['format']['duration']) <= 3
    assert result.path.stat().st_size <= 256 * 1024


def test_long_noisy_video_meets_all_limits(tmp_path):
    source = tmp_path / 'input.mp4'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi',
                    '-i', 'testsrc2=size=640x360:rate=30', '-f', 'lavfi', '-i', 'sine=frequency=440',
                    '-t', '4', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(source)], check=True)
    result = convert(source, tmp_path, start=0.5)
    info = probe(result.path)
    assert result.format == 'video'
    assert '0.5' in result.note
    assert float(info['format']['duration']) <= 3
    assert info['streams'][0]['codec_name'] == 'vp9'
    assert max(info['streams'][0]['width'], info['streams'][0]['height']) == 512
    assert all(s['codec_type'] != 'audio' for s in info['streams'])
    assert result.path.stat().st_size <= 256 * 1024


def test_invalid_file_has_friendly_error(tmp_path):
    source = tmp_path / 'bad'
    source.write_text('not media')
    with pytest.raises(ConversionError):
        convert(source, tmp_path)


@pytest.mark.parametrize('extension', ['webp', 'png'])
def test_animated_images_preserve_alpha(tmp_path, extension):
    source = tmp_path / f'input.{extension}'
    frames = []
    for x in (0, 20, 40):
        image = Image.new('RGBA', (64, 64))
        ImageDraw.Draw(image).ellipse((x, 20, x + 15, 40), fill='red')
        frames.append(image)
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=100, loop=0, lossless=True)
    result = convert(source, tmp_path)
    assert result.format == 'video'
    assert probe(result.path)['streams'][0]['tags'].get('alpha_mode') == '1'
    # The decoder must be libvpx: FFmpeg's native VP9 decoder drops alpha.
    decoded = tmp_path / 'frame.png'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-c:v', 'libvpx-vp9', '-i', str(result.path),
                    '-frames:v', '1', str(decoded)], check=True)
    with Image.open(decoded) as output:
        assert output.getpixel((0, 0))[3] == 0

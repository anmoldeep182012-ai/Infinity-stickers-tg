"""Bounded, local conversion; no third-party media processing services."""
import gzip
import json
import math
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 25_000_000
STATIC_LIMIT = 512 * 1024
VIDEO_LIMIT = 256 * 1024


class ConversionError(Exception):
    pass


@dataclass
class Converted:
    path: Path
    format: str
    note: str = ''


def run(args):
    try:
        return subprocess.run(args, capture_output=True, check=True, timeout=180).stdout
    except subprocess.TimeoutExpired:
        raise ConversionError('Conversion took too long. Try a shorter clip.') from None
    except subprocess.CalledProcessError:
        raise ConversionError('Could not decode this file. Try sending it as PNG, GIF or MP4.') from None


def probe(path):
    return json.loads(run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)]))


def dimensions(width, height):
    factor = 512 / max(width, height)
    return max(1, round(width * factor)), max(1, round(height * factor))


def static(image, directory):
    image = ImageOps.exif_transpose(image).convert('RGBA')
    image = image.resize(dimensions(*image.size), Image.Resampling.LANCZOS)
    path = directory / 'sticker.webp'
    image.save(path, 'WEBP', lossless=True, method=6, exact=True)
    if path.stat().st_size > STATIC_LIMIT:
        for quality in (100, 97, 94, 90, 85, 75):
            image.save(path, 'WEBP', quality=quality, method=6, exact=True)
            if path.stat().st_size <= STATIC_LIMIT:
                break
    if path.stat().st_size > STATIC_LIMIT:
        raise ConversionError('Could not compress this image to the Telegram size limit.')
    return Converted(path, 'static')


def tgs(source, directory):
    if source.stat().st_size > 64 * 1024:
        raise ConversionError('A TGS sticker cannot exceed 64 KB.')
    try:
        with gzip.open(source, 'rb') as stream:
            raw = stream.read(2_000_001)
        if len(raw) > 2_000_000:
            raise ValueError()
        animation = json.loads(raw)
        duration = (animation['op'] - animation.get('ip', 0)) / animation['fr']
        if animation['w'] != 512 or animation['h'] != 512 or not 0 < duration <= 3:
            raise ValueError()
    except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError):
        raise ConversionError('The TGS must be 512×512 pixels and no longer than 3 seconds.') from None
    path = directory / 'sticker.tgs'
    path.write_bytes(source.read_bytes())
    return Converted(path, 'animated')


def animated_image(image, directory, start):
    """Decode GIF/APNG/animated WebP with Pillow, including disposal and alpha."""
    frames = directory / 'frames'
    frames.mkdir()
    elapsed = 0.0
    count = 0
    sample = start
    # Keep only the selected interval on disk, never expand an unbounded animation.
    for index in range(3000):
        try:
            image.seek(index)
        except EOFError:
            break
        duration = max(0.01, float(image.info.get('duration', 100)) / 1000)
        end = elapsed + duration
        while sample < min(end, start + 3) - 1e-8:
            frame = image.convert('RGBA')
            frame = frame.resize(dimensions(*frame.size), Image.Resampling.LANCZOS)
            frame.save(frames / f'{count:04d}.png')
            count += 1
            sample = start + count / 30
        elapsed = end
        if elapsed >= start + 3:
            break
    if count == 0:
        raise ConversionError('The selected start time is outside the animation.')
    return ['-framerate', '30', '-i', str(frames / '%04d.png')], count / 30, elapsed >= start + 3


def encode_video(inputs, directory, duration, fps, note=''):
    path = directory / 'sticker.webm'
    # Keep the long side exactly 512 even for extreme portrait ratios.
    scale = "scale=w='if(gte(iw,ih),512,max(1,round(iw*512/ih)))':h='if(gte(iw,ih),max(1,round(ih*512/iw)),512)':flags=lanczos"
    vf = f'{scale},setsar=1,fps={fps},format=yuva420p'
    base = ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-threads', '2', *inputs,
            '-t', str(min(duration, 3)), '-map', '0:v:0', '-an', '-sn', '-dn', '-map_metadata', '-1',
            '-vf', vf, '-c:v', 'libvpx-vp9', '-pix_fmt', 'yuva420p', '-threads', '2',
            '-auto-alt-ref', '0', '-deadline', 'good', '-cpu-used', '2']
    # Prefer near-lossless visual quality; use two-pass bitrate only if necessary.
    run([*base, '-crf', '16', '-b:v', '0', str(path)])
    if path.stat().st_size > VIDEO_LIMIT:
        bitrate = int(235 * 1024 * 8 / max(duration, 0.1))
        for attempt in range(4):
            log = str(directory / 'vp9-pass')
            options = ['-b:v', str(bitrate), '-passlogfile', log]
            run([*base, *options, '-pass', '1', '-f', 'null', '/dev/null'])
            run([*base, *options, '-pass', '2', str(path)])
            if path.stat().st_size <= VIDEO_LIMIT:
                break
            bitrate = int(bitrate * min(0.85, VIDEO_LIMIT / path.stat().st_size * 0.92))
    info = probe(path)
    stream = next(s for s in info['streams'] if s['codec_type'] == 'video')
    actual_duration = float(info['format']['duration'])
    if (path.stat().st_size > VIDEO_LIMIT or actual_duration > 3.01
            or max(stream['width'], stream['height']) != 512
            or stream['codec_name'] != 'vp9'
            or any(s['codec_type'] == 'audio' for s in info['streams'])):
        raise ConversionError('Could not fit this video within the Telegram limits.')
    return Converted(path, 'video', note)


def convert(source, directory, *, start=0, is_tgs=False):
    source, directory = Path(source), Path(directory)
    if is_tgs:
        return tgs(source, directory)
    try:
        image = Image.open(source)
    except (UnidentifiedImageError, OSError):
        image = None
    if image is not None:
        with image:
            if not getattr(image, 'is_animated', False):
                return static(image, directory)
            inputs, duration, trimmed = animated_image(image, directory, start)
            note = f'Clip starts at {start:g} s, up to 3 s long.' if trimmed or start else ''
            return encode_video(inputs, directory, duration, 30, note)
    info = probe(source)
    streams = [s for s in info['streams'] if s['codec_type'] == 'video']
    if not streams:
        raise ConversionError('Send an image, GIF or video rather than an audio file.')
    stream = streams[0]
    if stream.get('width', 0) * stream.get('height', 0) > 25_000_000:
        raise ConversionError('The resolution is too large; send it at 4K or lower.')
    duration = float(info.get('format', {}).get('duration') or stream.get('duration') or 3)
    if not math.isfinite(duration) or start >= duration:
        raise ConversionError('The selected start time is outside the video.')
    try:
        fps = min(30, max(1, float(Fraction(stream.get('avg_frame_rate', '30')))))
    except (ValueError, ZeroDivisionError):
        fps = 30
    # Preserve an existing compliant video sticker byte-for-byte, including alpha.
    if (start == 0 and stream.get('codec_name') == 'vp9'
            and 'webm' in info.get('format', {}).get('format_name', '')
            and max(stream.get('width', 0), stream.get('height', 0)) == 512
            and 0 < duration <= 3 and source.stat().st_size <= VIDEO_LIMIT
            and not any(s['codec_type'] == 'audio' for s in info['streams'])):
        try:
            original_fps = float(Fraction(stream.get('avg_frame_rate', '0')))
        except (ValueError, ZeroDivisionError):
            original_fps = 0
        if 0 < original_fps <= 30:
            path = directory / 'sticker.webm'
            path.write_bytes(source.read_bytes())
            return Converted(path, 'video')
    # Quantize down to whole frames so container timestamps never exceed 3 s.
    duration_out = min(3, duration - start)
    duration_out = max(1 / fps, math.floor(duration_out * fps) / fps)
    note = f'Clip starts at {start:g} s, up to 3 s long.' if duration - start > 3 or start else ''
    return encode_video(['-ss', str(start), '-i', str(source)], directory, duration_out, fps, note)

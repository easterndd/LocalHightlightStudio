"""Low-resolution analysis proxy generation for scene and vision stages."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from subprocess import TimeoutExpired

from app.core.logging import get_logger
from app.media.ffmpeg_utils import _ffmpeg_cmd, probe_video, run_cmd
from app.media.gpu_accel import (
    decode_input_args,
    encoder_attempts,
    encoder_name,
    video_accel_capabilities,
    video_accel_mode,
)
from app.media.video_commands import NVENC_H264_ARGS, _video_encode_args

logger = get_logger(__name__)

PROXY_VERSION = 2
DEFAULT_MAX_DIMENSION = 960
SHORT_LOW_RES_DURATION_SEC = 120.0
LOW_RES_PIXEL_LIMIT = 1280 * 720


@dataclass(frozen=True)
class AnalysisProxyResult:
    path: Path
    used_proxy: bool
    width: int
    height: int
    decode_mode: str
    encoder: str
    cache_hit: bool = False
    fallback_reason: str = ""


def analysis_proxy_dimensions(width: int, height: int, max_dimension: int = DEFAULT_MAX_DIMENSION) -> tuple[int, int]:
    """Scale within ``max_dimension`` while preserving aspect ratio/even sizes."""
    width = max(2, int(width or 0))
    height = max(2, int(height or 0))
    limit = max(2, int(max_dimension or DEFAULT_MAX_DIMENSION))
    longest = max(width, height)
    if longest <= limit:
        return _even(width), _even(height)
    scale = limit / float(longest)
    return _even(round(width * scale)), _even(round(height * scale))


def should_use_analysis_proxy(width: int, height: int, duration_sec: float, max_dimension: int = DEFAULT_MAX_DIMENSION) -> bool:
    """Avoid proxy setup for already-small or very short 720p-and-lower inputs."""
    width = max(0, int(width or 0))
    height = max(0, int(height or 0))
    if max(width, height) <= max(2, int(max_dimension or DEFAULT_MAX_DIMENSION)):
        return False
    if float(duration_sec or 0.0) < SHORT_LOW_RES_DURATION_SEC and width * height <= LOW_RES_PIXEL_LIMIT:
        return False
    return True


async def ensure_analysis_proxy(
    source: Path,
    cache_dir: Path,
    *,
    max_dimension: int = DEFAULT_MAX_DIMENSION,
    use_gpu: bool = True,
) -> AnalysisProxyResult:
    """Create/reuse a timestamp-preserving video-only analysis proxy.

    GPU generation is attempted only when NVDEC, NVENC and ``scale_cuda`` are
    available. Any GPU failure falls back once to software decode/scale/encode.
    Validation failure is surfaced to the caller, which can safely use source.
    """
    source = Path(source)
    metadata = await probe_video(source)
    target_width, target_height = analysis_proxy_dimensions(
        metadata.width,
        metadata.height,
        max_dimension,
    )
    if not should_use_analysis_proxy(
        metadata.width,
        metadata.height,
        metadata.duration_sec,
        max_dimension,
    ):
        return AnalysisProxyResult(
            path=source,
            used_proxy=False,
            width=metadata.width,
            height=metadata.height,
            decode_mode="source",
            encoder="source",
        )

    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    identity = _source_identity(source, metadata, max_dimension)
    target = cache_dir / f"analysis_{identity}_{target_width}x{target_height}.mp4"
    if await _valid_proxy(target, metadata.duration_sec, target_width, target_height):
        logger.info(
            "analysis_proxy_ready",
            path=str(target),
            resolution=f"{target_width}x{target_height}",
            cache_hit=True,
        )
        return AnalysisProxyResult(
            path=target,
            used_proxy=True,
            width=target_width,
            height=target_height,
            decode_mode="cached",
            encoder="cached",
            cache_hit=True,
        )

    part = target.with_name(f"{target.stem}.part.mp4")
    part.unlink(missing_ok=True)
    codecs = encoder_attempts(use_gpu=use_gpu)
    gpu_requested = codecs[0] != "cpu"
    caps = video_accel_capabilities()
    gpu_decode_args = decode_input_args(
        metadata.codec,
        use_gpu="nvenc" in codecs,
        keep_frames_on_gpu=True,
    )
    gpu_ready = bool(gpu_requested and gpu_decode_args and caps.scale_cuda)
    fallback_reason = ""

    logger.info(
        "analysis_proxy_start",
        source=str(source),
        resolution=f"{target_width}x{target_height}",
        codec=metadata.codec,
        gpu_requested=gpu_requested,
        gpu_ready=gpu_ready,
        accel_policy=video_accel_mode(),
        ffmpeg=_ffmpeg_cmd(),
    )

    if gpu_ready:
        cmd = [
            _ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error",
            *gpu_decode_args,
            "-i", str(source),
            "-map", "0:v:0",
            "-vf", f"scale_cuda={target_width}:{target_height}:interp_algo=bilinear",
            "-an", "-sn", "-dn",
            *NVENC_H264_ARGS,
            "-rc", "vbr", "-b:v", "1000k", "-maxrate", "1300k", "-bufsize", "2600k",
            "-fps_mode", "passthrough",
            "-movflags", "+faststart",
            str(part),
        ]
        code, _, stderr = await run_cmd(cmd)
        if code == 0 and await _valid_proxy(part, metadata.duration_sec, target_width, target_height):
            part.replace(target)
            logger.info(
                "analysis_proxy_ready",
                path=str(target),
                resolution=f"{target_width}x{target_height}",
                decode_mode="nvdec",
                encoder="h264_nvenc",
                cache_hit=False,
            )
            return AnalysisProxyResult(
                path=target,
                used_proxy=True,
                width=target_width,
                height=target_height,
                decode_mode="nvdec",
                encoder="h264_nvenc",
            )
        fallback_reason = (stderr or "GPU proxy generation failed")[-600:]
        part.unlink(missing_ok=True)
        logger.warning(
            "analysis_proxy_gpu_fallback",
            mode="nvdec+scale_cuda+nvenc",
            accel_policy=video_accel_mode(),
            next_action="software_scale+nvenc" if gpu_requested else "cpu",
            error=fallback_reason,
        )

    def _software_command(encoder: str) -> list[str]:
        command = [
            _ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(source),
            "-map", "0:v:0",
            "-vf", f"scale={target_width}:{target_height}:flags=bilinear",
            "-an", "-sn", "-dn",
        ]
        if encoder == "nvenc":
            command.extend([
                *NVENC_H264_ARGS,
                "-rc", "vbr", "-b:v", "1000k", "-maxrate", "1300k", "-bufsize", "2600k",
            ])
        elif encoder == "amf":
            command.extend(_video_encode_args("amf", 1000, max_bitrate_kbps=1300))
        else:
            command.extend([
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
                "-maxrate", "1300k", "-bufsize", "2600k",
            ])
        command.extend(["-fps_mode", "passthrough", "-movflags", "+faststart", str(part)])
        return command

    if gpu_requested:
        remaining = list(codecs[:-1])
        if gpu_ready and remaining.count("nvenc") > 1:
            remaining.remove("nvenc")
        for gpu_attempt, codec in enumerate(remaining, 1):
            code, _, stderr = await run_cmd(_software_command(codec))
            if code == 0 and await _valid_proxy(part, metadata.duration_sec, target_width, target_height):
                part.replace(target)
                logger.info(
                    "analysis_proxy_ready",
                    path=str(target),
                    resolution=f"{target_width}x{target_height}",
                    decode_mode="software",
                    encoder=encoder_name(codec),
                    cache_hit=False,
                    accel_policy=video_accel_mode(),
                    attempt=gpu_attempt,
                )
                return AnalysisProxyResult(
                    path=target,
                    used_proxy=True,
                    width=target_width,
                    height=target_height,
                    decode_mode="software",
                    encoder=encoder_name(codec),
                )
            fallback_reason = (stderr or f"software-decode {codec} proxy generation failed")[-600:]
            part.unlink(missing_ok=True)
            logger.warning(
                "analysis_proxy_gpu_fallback",
                mode=f"software_scale+{codec}",
                accel_policy=video_accel_mode(),
                attempt=gpu_attempt,
                next_action="retry_gpu" if gpu_attempt < len(remaining) else "cpu",
                error=fallback_reason,
            )

    software_cmd = _software_command("cpu")
    code, _, stderr = await run_cmd(software_cmd)
    if code != 0 or not await _valid_proxy(part, metadata.duration_sec, target_width, target_height):
        part.unlink(missing_ok=True)
        raise RuntimeError(f"analysis proxy generation failed: {(stderr or fallback_reason)[-600:]}")

    part.replace(target)
    logger.info(
        "analysis_proxy_ready",
        path=str(target),
        resolution=f"{target_width}x{target_height}",
        decode_mode="software",
        encoder="libx264",
        cache_hit=False,
        accel_policy=video_accel_mode(),
        fallback_reason=fallback_reason,
    )
    return AnalysisProxyResult(
        path=target,
        used_proxy=True,
        width=target_width,
        height=target_height,
        decode_mode="software",
        encoder="libx264",
        fallback_reason=fallback_reason,
    )


def default_analysis_cache_dir(source: Path, output_dir: Path) -> Path:
    """Prefer the task workspace so normal job cleanup removes the proxy."""
    source = Path(source)
    if source.parent.name == "concat" and source.parent.parent.is_dir():
        return source.parent.parent / "analysis_proxy"
    return Path(output_dir) / ".cache" / "analysis_proxy"


def _source_identity(source: Path, metadata, max_dimension: int) -> str:
    stat = source.stat()
    payload = {
        "version": PROXY_VERSION,
        "path": str(source.resolve()),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "codec": metadata.codec,
        "width": metadata.width,
        "height": metadata.height,
        "fps": round(float(metadata.fps or 0.0), 6),
        "duration": round(float(metadata.duration_sec or 0.0), 3),
        "max_dimension": int(max_dimension),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


async def _valid_proxy(path: Path, source_duration: float, width: int, height: int) -> bool:
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    try:
        metadata = await probe_video(path)
    except Exception:
        return False
    tolerance = max(0.1, float(source_duration or 0.0) * 0.001)
    if not (
        metadata.width == width
        and metadata.height == height
        and abs(metadata.duration_sec - float(source_duration or 0.0)) <= tolerance
    ):
        return False
    # A corrupt MP4 sample table can report the right dimensions and duration.
    try:
        code, progress, _ = await run_cmd([
            _ffmpeg_cmd(), "-hide_banner", "-loglevel", "error", "-ss", "0.1", "-i", str(path),
            "-map", "0:v:0", "-frames:v", "1", "-progress", "pipe:1", "-f", "null", "-",
        ], timeout=20)
    except (OSError, TimeoutExpired):
        return False
    return code == 0 and "frame=1" in progress.splitlines()


def _even(value: int) -> int:
    value = max(2, int(value))
    return value if value % 2 == 0 else value - 1

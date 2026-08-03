"""Single-pass final delivery renderer.

The optimized path combines precise body cutting, optional ending inputs and
final watermarking into one video encode. Every highlight ending mode uses the
same plan: body -> zero, one or two endings -> watermark -> final encode.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path

from app.core.logging import get_logger
from app.media.ffmpeg_utils import _ffmpeg_cmd, probe_video, run_cmd
from app.media.gpu_accel import (
    cpu_fallback_allowed,
    decode_input_args,
    nvenc_requested,
    video_accel_mode,
)
from app.media.watermark_renderer import (
    build_final_watermark_encode_args,
    prepare_watermark_for_delivery,
)

logger = get_logger(__name__)


UNIFIED_DELIVERY_MODES = frozenset({
    "keep_source_tail_append_ending",
    "trim_source_tail_append_ending",
    "keep_source_tail_only",
    "body_only_to_source_end",
})


def supports_unified_delivery_mode(mode: str) -> bool:
    """Whether an ending mode can be assembled in one final FFmpeg command."""
    return (mode or "").strip() in UNIFIED_DELIVERY_MODES


@dataclass(frozen=True)
class DeliveryPlan:
    """All media inputs required to produce one final highlight output."""

    mode: str
    source_path: Path
    output_path: Path
    start_sec: float
    end_sec: float
    ending_paths: tuple[Path, ...] = ()
    title: str = ""
    template_path: str | None = None
    template_id: str | None = None
    drama_name: str = ""
    final_video_bitrate_kbps: int = 4000
    use_gpu: bool = True


@dataclass(frozen=True)
class DeliveryRenderResult:
    mode: str
    watermark_mode: str
    expected_duration_sec: float
    encoder: str
    decode_mode: str
    render_pass_count: int = 1


async def render_portrait_delivery(
    source_path: Path,
    output_path: Path,
    start_sec: float,
    end_sec: float,
    *,
    ending_paths: list[Path] | None = None,
    title: str = "",
    template_path: str | None = None,
    template_id: str | None = None,
    drama_name: str = "",
    final_video_bitrate_kbps: int = 4000,
    use_gpu: bool = True,
    delivery_mode: str = "body_only_to_source_end",
) -> DeliveryRenderResult:
    """Backward-compatible wrapper for the unified final delivery renderer."""
    return await render_delivery(
        DeliveryPlan(
            mode=delivery_mode,
            source_path=Path(source_path),
            output_path=Path(output_path),
            start_sec=start_sec,
            end_sec=end_sec,
            ending_paths=tuple(Path(path) for path in (ending_paths or [])),
            title=title,
            template_path=template_path,
            template_id=template_id,
            drama_name=drama_name,
            final_video_bitrate_kbps=final_video_bitrate_kbps,
            use_gpu=use_gpu,
        )
    )


async def render_delivery(plan: DeliveryPlan) -> DeliveryRenderResult:
    """Render one final output for any supported highlight ending mode."""
    if not supports_unified_delivery_mode(plan.mode):
        raise ValueError(f"unsupported unified delivery mode: {plan.mode}")

    source_path = Path(plan.source_path)
    output_path = Path(plan.output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    body_duration = max(float(plan.end_sec) - float(plan.start_sec), 0.5)
    endings = [Path(path) for path in plan.ending_paths if Path(path).is_file()]

    source_meta = await probe_video(source_path)
    if source_meta.width <= 0 or source_meta.height <= 0:
        raise ValueError("single-pass delivery renderer requires a valid source resolution")

    ending_meta = await asyncio.gather(*(probe_video(path) for path in endings))
    expected_duration = body_duration + sum(meta.duration_sec for meta in ending_meta)
    prepared = await asyncio.to_thread(
        prepare_watermark_for_delivery,
        str(source_path),
        str(output_path),
        plan.title,
        plan.template_path,
        plan.template_id,
        plan.drama_name,
    )
    if not prepared.canvas_path and not prepared.vf:
        raise RuntimeError("watermark preparation returned no canvas or filter")

    all_meta = [source_meta, *ending_meta]
    target_width = source_meta.width
    target_height = source_meta.height
    target_fps = 25

    gpu_requested = nvenc_requested(use_gpu=plan.use_gpu)
    gpu_decode_args = decode_input_args(
        source_meta.codec,
        use_gpu=gpu_requested,
        keep_frames_on_gpu=False,
    )
    attempts: list[tuple[str, list[str], str]] = []
    if gpu_requested and gpu_decode_args:
        attempts.append(("nvdec+software_filter+nvenc", gpu_decode_args, "nvenc"))
    if gpu_requested:
        attempts.append(("software_decode+software_filter+nvenc", [], "nvenc"))
        if not gpu_decode_args and video_accel_mode() == "require_gpu":
            attempts.append(("software_decode+software_filter+nvenc_retry", [], "nvenc"))
    if cpu_fallback_allowed(use_gpu=plan.use_gpu):
        attempts.append(("cpu_fallback", [], "cpu"))

    part_path = output_path.with_name(f"{output_path.stem}.part{output_path.suffix or '.mp4'}")
    last_error = ""
    seen: set[tuple[str, ...]] = set()
    for attempt_index, (mode, input_accel_args, codec) in enumerate(attempts, 1):
        part_path.unlink(missing_ok=True)
        command = _build_command(
            source_path,
            endings,
            all_meta,
            part_path,
            plan.start_sec,
            body_duration,
            expected_duration,
            target_width,
            target_height,
            target_fps,
            input_accel_args,
            codec,
            plan.final_video_bitrate_kbps,
            prepared.canvas_path,
            prepared.vf,
        )
        signature = tuple(command)
        # Keep the deliberate GPU retry even when it has the same FFmpeg
        # arguments; NVENC session failures can be transient.
        if signature in seen and not mode.endswith("_retry"):
            continue
        seen.add(signature)
        code, _, stderr = await run_cmd(command)
        if code == 0 and await _valid_output(
            part_path,
            expected_duration,
            target_width,
            target_height,
        ):
            part_path.replace(output_path)
            logger.info(
                "delivery_render_done",
                mode=mode,
                encoder="h264_nvenc" if codec == "nvenc" else "libx264",
                accel_policy=video_accel_mode(),
                delivery_mode=plan.mode,
                ffmpeg=_ffmpeg_cmd(),
                watermark_mode=prepared.mode,
                render_pass_count=1,
                duration=round(expected_duration, 3),
                out=output_path.name,
            )
            return DeliveryRenderResult(
                mode=mode,
                watermark_mode=prepared.mode,
                expected_duration_sec=expected_duration,
                encoder="h264_nvenc" if codec == "nvenc" else "libx264",
                decode_mode=("nvdec" if mode.startswith("nvdec+") else "software"),
            )

        last_error = (stderr or "single-pass delivery validation failed")[-1000:]
        logger.warning(
            "video_accel_fallback",
            stage="delivery_render",
            mode=mode,
            attempt=attempt_index,
            accel_policy=video_accel_mode(),
            next_action=("retry" if attempt_index < len(attempts) else "fail"),
            error=last_error,
        )

    part_path.unlink(missing_ok=True)
    raise RuntimeError(f"single-pass delivery render failed after GPU retry and CPU fallback: {last_error}")


def _build_command(
    source_path: Path,
    endings: list[Path],
    media_meta: list,
    output_path: Path,
    start_sec: float,
    body_duration: float,
    expected_duration: float,
    width: int,
    height: int,
    fps: int,
    input_accel_args: list[str],
    codec: str,
    bitrate_kbps: int,
    canvas_path: str,
    legacy_vf: str,
) -> list[str]:
    command = [_ffmpeg_cmd(), "-y", "-hide_banner", "-loglevel", "error"]
    # FFmpeg input options apply only to the following input.  Apply the GPU
    # decode policy to every body/tail/ending input, not just the body.  When
    # any input does not support NVDEC, its command attempt naturally falls
    # through to software decode + NVENC without adding another encode pass.
    input_paths = [source_path, *endings]
    for index, (path, meta) in enumerate(zip(input_paths, media_meta)):
        accel_args = input_accel_args if index == 0 else decode_input_args(
            getattr(meta, "codec", ""),
            use_gpu=bool(input_accel_args),
            keep_frames_on_gpu=False,
        )
        command.extend(accel_args)
        if index == 0:
            command.extend([
                "-ss", f"{max(0.0, float(start_sec)):.3f}",
                "-t", f"{body_duration:.3f}",
            ])
        command.extend(["-i", str(path)])
    canvas_index = len(media_meta)
    if canvas_path:
        command.extend(["-i", canvas_path])

    filters: list[str] = []
    video_labels: list[str] = []
    audio_labels: list[str] = []
    for index, meta in enumerate(media_meta):
        if index == 0:
            video_filter = (
                f"[{index}:v]setpts=PTS-STARTPTS,fps={fps},"
                f"setsar=1,format=yuv420p[v{index}]"
            )
            duration = body_duration
        else:
            video_filter = (
                f"[{index}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,"
                f"setpts=PTS-STARTPTS,fps={fps},setsar=1,format=yuv420p[v{index}]"
            )
            duration = max(0.04, float(meta.duration_sec or 0.0))
        filters.append(video_filter)
        video_labels.append(f"[v{index}]")

        if getattr(meta, "audio_codec", ""):
            filters.append(
                f"[{index}:a]aresample=48000:async=1:first_pts=0,"
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[a{index}]"
            )
        else:
            filters.append(
                "anullsrc=channel_layout=stereo:sample_rate=48000,"
                f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[a{index}]"
            )
        audio_labels.append(f"[a{index}]")

    concat_inputs = "".join(
        video + audio for video, audio in zip(video_labels, audio_labels)
    )
    filters.append(
        f"{concat_inputs}concat=n={len(media_meta)}:v=1:a=1[basev][basea]"
    )

    if canvas_path:
        filters.append(f"[{canvas_index}:v]format=rgba[wm]")
        filters.append(
            "[basev][wm]overlay=0:0:eof_action=repeat:shortest=0[vout]"
        )
    else:
        filters.append(f"[basev]{legacy_vf}[vout]")

    command.extend(
        [
            "-filter_complex", ";".join(filters),
            "-map", "[vout]",
            "-map", "[basea]",
            *build_final_watermark_encode_args(codec, bitrate_kbps),
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
            "-r", str(fps),
            "-sc_threshold", "0", "-g", "99999",
            "-t", f"{expected_duration:.3f}",
            "-avoid_negative_ts", "make_zero",
            "-movflags", "+faststart",
            str(output_path),
        ]
    )
    return command


async def _valid_output(path: Path, expected_duration: float, width: int, height: int) -> bool:
    if not path.is_file() or path.stat().st_size <= 0:
        return False
    try:
        metadata = await probe_video(path)
    except Exception:
        return False
    tolerance = max(0.5, expected_duration * 0.01)
    return (
        metadata.width == width
        and metadata.height == height
        and bool(metadata.audio_codec)
        and abs(metadata.duration_sec - expected_duration) <= tolerance
    )

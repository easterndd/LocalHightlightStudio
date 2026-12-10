#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Video watermark helpers."""

import hashlib
import os
import re
import subprocess
import time
from dataclasses import dataclass

try:
    import config as config_module
    from .video_cut import build_force_keyframes
    from .media_probe import (
        get_video_resolution,
        probe_media_info,
    )
    from .gpu_accel import encoder_attempts, decode_input_args, video_accel_mode
    from .video_commands import ffmpeg_resource_args
    from .process_utils import hidden_process_kwargs
    from .utils import _esc
    from .watermark_template import (
        build_filter_plan_from_template,
        build_text_only_filter_plan_from_template,
        build_vf_from_template,
        title_drawtext_filters,
    )
except ImportError:
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import config as config_module
    from video_cut import build_force_keyframes
    from media_probe import (
        get_video_resolution,
        probe_media_info,
    )
    from gpu_accel import encoder_attempts, decode_input_args, video_accel_mode
    from video_commands import ffmpeg_resource_args
    from process_utils import hidden_process_kwargs
    from utils import _esc
    from watermark_template import (
        build_filter_plan_from_template,
        build_text_only_filter_plan_from_template,
        build_vf_from_template,
        title_drawtext_filters,
    )


def _build_legacy_vf(title: str, input_path: str = None) -> str:
    """Build the original fixed three-layer watermark."""
    width, height = 1920, 1080
    if input_path:
        width, height = get_video_resolution(input_path)
    is_portrait = height > width

    if is_portrait:
        ref_width, ref_height = 1080, 1920
        base_title_fontsize = 48
        base_bottom_fontsize = 42
        base_nm_fontsize = 36
        base_padding = 48
        base_nm_y_ratio = 0.80
    else:
        ref_width, ref_height = 1920, 1080
        base_title_fontsize = 48
        base_bottom_fontsize = 46
        base_nm_fontsize = 54
        base_padding = 72
        base_nm_y_ratio = 0.78

    scale_factor = min(width / ref_width, height / ref_height)
    title_fontsize = max(14, int(base_title_fontsize * scale_factor))
    bottom_fontsize = max(12, int(base_bottom_fontsize * scale_factor))
    nm_fontsize = max(10, int(base_nm_fontsize * scale_factor))
    padding = max(10, int(base_padding * scale_factor))
    borderw = max(1, int(2 * scale_factor))

    font_candidates = [
        ("SimHei", "C:/Windows/Fonts/simhei.ttf"),
        ("Microsoft YaHei", "C:/Windows/Fonts/msyh.ttc"),
        ("Arial", "C:/Windows/Fonts/arial.ttf"),
    ]
    font_name = font_candidates[0][0]
    font_path = ""
    for candidate, test_path in font_candidates:
        if os.path.exists(test_path):
            font_name = candidate
            font_path = test_path
            break
    font_arg = (
        f"fontfile='{_esc(font_path)}'"
        if font_path
        else f"font='{_esc(font_name)}'"
    )

    title_filters = title_drawtext_filters(
        {}, title, width // 2, padding + title_fontsize // 2,
        title_fontsize, borderw, font_path, width, height, font_name=font_name,
    ) if title else []
    return ",".join(
        [
            *title_filters,
            f"drawtext={font_arg}:text='剧情纯属虚构 请勿模仿':fontsize={bottom_fontsize}:fontcolor=white:borderw={borderw}:bordercolor=black:x=(w-text_w)/2:y=h-text_h-{padding}",
            f"drawtext={font_arg}:text='NM':fontsize={nm_fontsize}:fontcolor=white@0.12:borderw=0:x=w*0.65:y=h*{base_nm_y_ratio}",
        ]
    )


def build_vf(
    title: str,
    input_path: str = None,
    template_path: str = None,
    template_id: str = None,
    drama_name: str = None,
) -> str:
    """Build the FFmpeg video filter for a custom template or legacy watermark."""
    if template_path:
        try:
            vf = build_vf_from_template(
                template_path,
                input_path,
                template_id=template_id,
                drama_name=drama_name,
            )
            if vf:
                return vf
        except Exception as exc:
            print("[WARN] Custom watermark template failed; using legacy watermark:", exc, flush=True)
    return _build_legacy_vf(title, input_path)


def add_watermark_to_video(
    input_path,
    output_path,
    title,
    start_times=None,
    end_times=None,
    template_path=None,
    template_id=None,
    drama_name=None,
    final_video_bitrate_kbps=4000,
):
    """Add a watermark and perform the final user-bitrate delivery encode."""
    try:
        input_info = probe_media_info(input_path)
        duration = float(input_info.get("duration") or 0.0)
        target_bitrate = max(800, min(int(final_video_bitrate_kbps or 4000), 50000))
        print(
            f"[BITRATE] 最终水印编码: fixed={target_bitrate}kbps source="
            f"{input_info.get('video_bitrate_kbps') or 'unknown'}kbps",
            flush=True,
        )
        keyframes = (
            build_force_keyframes(start_times, end_times)
            if start_times and end_times
            else ""
        )
        os.makedirs(os.path.dirname(output_path), exist_ok=True)

        if template_path:
            try:
                plan = build_filter_plan_from_template(
                    template_path,
                    input_path,
                    template_id=template_id,
                    drama_name=drama_name,
                )
                if plan.filter_complex:
                    canvas_path = _render_watermark_canvas(
                        plan,
                        input_path,
                        output_path,
                        template_path,
                        template_id,
                        drama_name,
                    )
                    if canvas_path and _run_canvas_overlay(
                        input_path,
                        output_path,
                        canvas_path,
                        keyframes,
                        target_bitrate,
                        duration,
                    ):
                        mode = "partial" if plan.skipped_image_ids else "full"
                        return True, mode

                if plan.has_extra_inputs():
                    print("[WARN] Full watermark canvas failed; trying text-only canvas.", flush=True)
                    text_plan = build_text_only_filter_plan_from_template(
                        template_path,
                        input_path,
                        template_id=template_id,
                        drama_name=drama_name,
                    )
                    if text_plan.filter_complex:
                        canvas_path = _render_watermark_canvas(
                            text_plan,
                            input_path,
                            output_path,
                            template_path,
                            template_id,
                            drama_name,
                            cache_suffix="text",
                        )
                        if canvas_path and _run_canvas_overlay(
                            input_path,
                            output_path,
                            canvas_path,
                            keyframes,
                            target_bitrate,
                            duration,
                        ):
                            return True, "text_only"
            except Exception as exc:
                print("[WARN] Custom watermark preparation failed:", exc, flush=True)

        vf = build_vf(
            title,
            input_path,
            template_path=template_path,
            template_id=template_id,
            drama_name=drama_name,
        )
        if _run_vf(
            input_path,
            output_path,
            vf,
            keyframes,
            target_bitrate,
            duration,
        ):
            return True, "legacy"
        return False, "failed"
    except Exception as exc:
        print("[ERROR] Watermark failed:", exc, flush=True)
        return False, "failed"


@dataclass(frozen=True)
class PreparedWatermark:
    """Reusable watermark representation for a caller-owned FFmpeg encode."""

    canvas_path: str = ""
    vf: str = ""
    mode: str = ""


def prepare_watermark_for_delivery(
    input_path,
    output_path,
    title,
    template_path=None,
    template_id=None,
    drama_name=None,
):
    """Prepare a watermark canvas/filter without encoding the input video."""
    if template_path:
        try:
            plan = build_filter_plan_from_template(
                template_path,
                input_path,
                template_id=template_id,
                drama_name=drama_name,
            )
            if plan.filter_complex:
                canvas_path = _render_watermark_canvas(
                    plan,
                    input_path,
                    output_path,
                    template_path,
                    template_id,
                    drama_name,
                )
                if canvas_path:
                    mode = "partial" if plan.skipped_image_ids else "full"
                    return PreparedWatermark(canvas_path=canvas_path, mode=mode)

            if plan.has_extra_inputs():
                text_plan = build_text_only_filter_plan_from_template(
                    template_path,
                    input_path,
                    template_id=template_id,
                    drama_name=drama_name,
                )
                if text_plan.filter_complex:
                    canvas_path = _render_watermark_canvas(
                        text_plan,
                        input_path,
                        output_path,
                        template_path,
                        template_id,
                        drama_name,
                        cache_suffix="text",
                    )
                    if canvas_path:
                        return PreparedWatermark(canvas_path=canvas_path, mode="text_only")
        except Exception as exc:
            print("[WARN] Single-pass watermark preparation failed:", exc, flush=True)

    vf = build_vf(
        title,
        input_path,
        template_path=template_path,
        template_id=template_id,
        drama_name=drama_name,
    )
    return PreparedWatermark(vf=vf, mode="legacy")


def _canvas_cache_key(
    plan,
    template_path,
    template_id,
    drama_name,
    width,
    height,
    cache_suffix,
):
    digest = hashlib.sha256()
    digest.update(str(template_id or "").encode("utf-8"))
    digest.update(str(drama_name or "").encode("utf-8"))
    digest.update(f"{width}x{height}:{cache_suffix}".encode("ascii"))
    digest.update(plan.filter_complex.encode("utf-8"))
    if template_path and os.path.exists(template_path):
        with open(template_path, "rb") as template_file:
            digest.update(template_file.read())
    for image_path in plan.extra_inputs:
        stat = os.stat(image_path)
        digest.update(os.path.abspath(image_path).encode("utf-8"))
        digest.update(f"{stat.st_size}:{stat.st_mtime_ns}".encode("ascii"))
    return digest.hexdigest()[:20]


def _render_watermark_canvas(
    plan,
    input_path,
    output_path,
    template_path,
    template_id,
    drama_name,
    cache_suffix="full",
):
    width, height = get_video_resolution(input_path)
    cache_dir = os.path.join(os.path.dirname(output_path), "watermark_cache")
    os.makedirs(cache_dir, exist_ok=True)
    cache_key = _canvas_cache_key(
        plan,
        template_path,
        template_id,
        drama_name,
        width,
        height,
        cache_suffix,
    )
    canvas_path = os.path.join(cache_dir, f"{cache_key}.png")
    if os.path.exists(canvas_path) and os.path.getsize(canvas_path) > 0:
        print(f"[WATERMARK] canvas=cache path={canvas_path}", flush=True)
        return canvas_path

    temp_path = canvas_path + ".part.png"
    if os.path.exists(temp_path):
        os.remove(temp_path)

    cmd = [
        config_module.FFMPEG_EXE,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        *ffmpeg_resource_args(include_filter_complex=True),
        "-f",
        "lavfi",
        "-i",
        f"color=c=black@0.0:s={width}x{height}:r=1:d=1,format=rgba",
    ]
    for image_path in plan.extra_inputs:
        # A still image is decoded once. overlay=eof_action=repeat holds the frame.
        cmd.extend(["-i", image_path])
    cmd.extend(
        [
            "-filter_complex",
            plan.filter_complex,
            "-map",
            plan.output_label,
            "-frames:v",
            "1",
            "-c:v",
            "png",
            "-pix_fmt",
            "rgba",
            "-update",
            "1",
            temp_path,
        ]
    )
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **hidden_process_kwargs(),
        timeout=30,
    )
    if result.returncode != 0 or not os.path.exists(temp_path):
        if os.path.exists(temp_path):
            os.remove(temp_path)
        print(f"[WARN] Watermark canvas render failed: {result.stderr[-1000:]}", flush=True)
        return ""

    os.replace(temp_path, canvas_path)
    print(f"[WATERMARK] canvas=rendered path={canvas_path}", flush=True)
    return canvas_path


def _part_output_path(output_path):
    root, extension = os.path.splitext(output_path)
    return f"{root}.part{extension or '.mp4'}"


def _canvas_overlay_common_args(input_path, canvas_path, keyframes, use_gpu_decode=True):
    try:
        input_info = probe_media_info(input_path)
    except Exception:
        input_info = {}
    accel_args = decode_input_args(
        input_info.get("video_codec") or "",
        use_gpu=bool(use_gpu_decode) and "nvenc" in encoder_attempts(),
        keep_frames_on_gpu=False,
    )
    args = [
        config_module.FFMPEG_EXE,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        *ffmpeg_resource_args(include_filter_complex=True),
        *accel_args,
        "-i",
        input_path,
        "-i",
        canvas_path,
        "-filter_complex",
        "[1:v]format=rgba[wm];[0:v][wm]overlay=0:0:eof_action=repeat:shortest=0[vout]",
        "-map",
        "[vout]",
        "-r",
        "25",
        "-sc_threshold",
        "0",
        "-g",
        "99999",
    ]
    if keyframes:
        args.extend(["-force_key_frames", keyframes])
    return args


def _run_canvas_overlay(
    input_path,
    output_path,
    canvas_path,
    keyframes,
    target_bitrate,
    duration,
):
    common = _canvas_overlay_common_args(input_path, canvas_path, keyframes, True)
    software_common = _canvas_overlay_common_args(input_path, canvas_path, keyframes, False)
    return _run_watermark_encode(
        common,
        input_path,
        output_path,
        target_bitrate,
        duration,
        audio_copy=True,
        software_common_args=software_common,
    )


def _run_vf(input_path, output_path, vf, keyframes, target_bitrate, duration):
    try:
        input_info = probe_media_info(input_path)
    except Exception:
        input_info = {}

    def _common(use_gpu_decode):
        accel_args = decode_input_args(
            input_info.get("video_codec") or "",
            use_gpu=bool(use_gpu_decode) and "nvenc" in encoder_attempts(),
            keep_frames_on_gpu=False,
        )
        args = [
            config_module.FFMPEG_EXE,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            *ffmpeg_resource_args(False),
            *accel_args,
            "-i",
            input_path,
            "-vf",
            vf,
            "-map",
            "0:v:0",
            "-r",
            "25",
            "-sc_threshold",
            "0",
            "-g",
            "99999",
        ]
        if keyframes:
            args.extend(["-force_key_frames", keyframes])
        return args

    common = _common(True)
    software_common = _common(False)
    return _run_watermark_encode(
        common,
        input_path,
        output_path,
        target_bitrate,
        duration,
        audio_copy=True,
        software_common_args=software_common,
    )


def _run_watermark_encode(
    common_args,
    input_path,
    output_path,
    target_bitrate,
    duration,
    audio_copy,
    software_common_args=None,
):
    part_path = _part_output_path(output_path)
    if os.path.exists(part_path):
        os.remove(part_path)

    last_error_text = ""
    last_out_time = 0.0
    attempts = []
    nvenc_attempt = 0
    for codec in encoder_attempts():
        if codec == "nvenc":
            # The first GPU attempt retains NVDEC where possible. The retry
            # deliberately uses software decode + NVENC, which isolates a
            # transient NVDEC/filter incompatibility without abandoning GPU
            # encoding.
            nvenc_attempt += 1
            attempts.append((
                codec,
                (
                    software_common_args
                    if nvenc_attempt > 1 and software_common_args is not None
                    else common_args
                ),
            ))
        else:
            attempts.append((codec, software_common_args or common_args))
    for codec, attempt_common_args in attempts:
        if os.path.exists(part_path):
            os.remove(part_path)

        command = list(attempt_common_args)
        command.extend(["-map", "0:a?"])
        command.extend(build_final_watermark_encode_args(codec, target_bitrate))
        if audio_copy:
            command.extend(["-c:a", "copy"])
        else:
            command.extend(["-c:a", "aac", "-b:a", "192k"])
        command.extend(["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", part_path])

        print(
            f"[WATERMARK] encoder={codec} fixed_bitrate={int(target_bitrate)}kbps "
            f"duration={duration:.3f} accel_policy={video_accel_mode()}",
            flush=True,
        )
        success, last_out_time, last_error_text = _run_ffmpeg_progress(command, duration)
        if success and _validate_watermark_output(part_path, duration):
            os.replace(part_path, output_path)
            print(
                "[WATERMARK_PROGRESS] percent=100.0 "
                "out_time={:.3f} duration={:.3f} speed=0 eta=0".format(duration, duration),
                flush=True,
            )
            return True
        if os.path.exists(part_path):
            os.remove(part_path)
        print(
            f"[WARN] Watermark {codec} encode failed; "
            f"out_time={last_out_time:.3f}s accel_policy={video_accel_mode()} "
            f"error={last_error_text[-600:]}",
            flush=True,
        )

    print(f"[ERROR] Watermark encode failed: {last_error_text[-1200:]}", flush=True)
    return False


def build_final_watermark_encode_args(codec: str, bitrate_kbps: int) -> list[str]:
    """Build final-delivery CBR arguments without consulting global profiles."""
    bitrate = max(800, min(int(bitrate_kbps or 4000), 50000))
    bufsize = bitrate * 2
    if codec in {"nvenc", "h264_nvenc"}:
        return [
            "-c:v", "h264_nvenc",
            "-preset", "p4",
            "-tune", "hq",
            "-rc", "cbr",
            "-b:v", f"{bitrate}k",
            "-minrate", f"{bitrate}k",
            "-maxrate", f"{bitrate}k",
            "-bufsize", f"{bufsize}k",
        ]
    if codec in {"amf", "h264_amf"}:
        return [
            "-c:v", "h264_amf", "-quality", "quality", "-rc", "cbr",
            "-b:v", f"{bitrate}k", "-minrate", f"{bitrate}k", "-maxrate", f"{bitrate}k",
            "-bufsize", f"{bufsize}k", "-filler_data", "1",
        ]
    return [
        "-c:v", "libx264",
        "-preset", "medium",
        "-b:v", f"{bitrate}k",
        "-minrate", f"{bitrate}k",
        "-maxrate", f"{bitrate}k",
        "-bufsize", f"{bufsize}k",
        "-x264-params", "nal-hrd=cbr:force-cfr=1",
    ]


def _preflight_encoder(common_args, target_bitrate, codec):
    command = list(common_args)
    command.extend(build_final_watermark_encode_args(codec, target_bitrate))
    command.extend(["-an", "-t", "1", "-f", "null", "NUL"])
    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        **hidden_process_kwargs(),
    )
    return result.returncode == 0


def _run_ffmpeg_progress(command, duration):
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        encoding="utf-8",
        errors="replace",
        **hidden_process_kwargs(),
    )
    last_out_time = 0.0
    last_emit = 0.0
    last_percent = -1
    speed = 0.0
    errors = []

    for raw_line in process.stdout:
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("out_time_us=") or line.startswith("out_time_ms="):
            try:
                last_out_time = max(last_out_time, int(line.split("=", 1)[1]) / 1_000_000.0)
            except ValueError:
                pass
        elif line.startswith("out_time="):
            parsed = _parse_ffmpeg_time(line.split("=", 1)[1])
            if parsed is not None:
                last_out_time = max(last_out_time, parsed)
        elif line.startswith("speed="):
            speed_match = re.search(r"([0-9.]+)x", line)
            if speed_match:
                speed = float(speed_match.group(1))
        elif "=" not in line or line.startswith("["):
            errors.append(line)
            errors = errors[-30:]

        now = time.monotonic()
        percent = min(99.5, (last_out_time / duration * 100.0) if duration > 0 else 0.0)
        whole_percent = int(percent)
        if duration > 0 and (
            whole_percent != last_percent and (now - last_emit >= 0.8 or whole_percent >= 99)
        ):
            remaining_media = max(0.0, duration - last_out_time)
            eta = remaining_media / speed if speed > 0 else -1.0
            print(
                "[WATERMARK_PROGRESS] "
                f"percent={percent:.1f} out_time={last_out_time:.3f} "
                f"duration={duration:.3f} speed={speed:.3f} eta={eta:.1f}",
                flush=True,
            )
            last_emit = now
            last_percent = whole_percent

    return_code = process.wait()
    return return_code == 0, last_out_time, "\n".join(errors)


def _parse_ffmpeg_time(value):
    try:
        hours, minutes, seconds = value.split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except (TypeError, ValueError):
        return None


def _validate_watermark_output(path, expected_duration):
    if not os.path.exists(path) or os.path.getsize(path) <= 0:
        return False
    info = probe_media_info(path)
    if not info.get("has_video"):
        return False
    actual_duration = float(info.get("duration") or 0.0)
    if expected_duration <= 0:
        return actual_duration > 0
    return actual_duration >= max(0.5, expected_duration - 1.0)

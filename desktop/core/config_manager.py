"""
配置管理模块
负责配置加载、保存和验证
"""

import os
import json
import sys
from dataclasses import dataclass, asdict
from dataclasses import fields
from typing import Optional

from core.runtime_paths import user_config_path


AUTH_CONFIG_VERSION = 1
LEGACY_SECRET_FIELDS = {
    "admin_api_key", "admin_client_id",
    "user_api_key", "user_client_id",
    "client_api_key", "client_client_id",
}


def get_runtime_config_path() -> str:
    if getattr(sys, "frozen", False):
        return str(user_config_path())
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")


HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_APPEND_ENDING = "keep_source_tail_append_ending"
HIGHLIGHT_MODE_TRIM_SOURCE_TAIL_APPEND_ENDING = "trim_source_tail_append_ending"
HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY = "keep_source_tail_only"
HIGHLIGHT_MODE_BODY_ONLY_TO_SOURCE_END = "body_only_to_source_end"
HIGHLIGHT_MODE_CHOICES = [
    HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_APPEND_ENDING,
    HIGHLIGHT_MODE_TRIM_SOURCE_TAIL_APPEND_ENDING,
    HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY,
    HIGHLIGHT_MODE_BODY_ONLY_TO_SOURCE_END,
]
LEGACY_HIGHLIGHT_MODE_MAP = {
    "body": HIGHLIGHT_MODE_TRIM_SOURCE_TAIL_APPEND_ENDING,
    "body_tail": HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_APPEND_ENDING,
    "body_independent_tail": HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY,
    "save_no_body": HIGHLIGHT_MODE_BODY_ONLY_TO_SOURCE_END,
}

OUTPUT_RESOLUTION_SOURCE = "source"
OUTPUT_RESOLUTION_PRESET = "preset"
OUTPUT_RESOLUTION_CUSTOM = "custom"
OUTPUT_RESOLUTION_CHOICES = [
    OUTPUT_RESOLUTION_SOURCE,
    OUTPUT_RESOLUTION_PRESET,
    OUTPUT_RESOLUTION_CUSTOM,
]
OUTPUT_RESOLUTION_PRESETS = {
    "360p": (360, 640),
    "540p": (540, 960),
    "720p": (720, 1280),
    "1080p": (1080, 1920),
    "portrait_360p": (360, 640),
    "portrait_540p": (540, 960),
    "portrait_720p": (720, 1280),
    "portrait_1080p": (1080, 1920),
    "landscape_360p": (640, 360),
    "landscape_540p": (960, 540),
    "landscape_720p": (1280, 720),
    "landscape_1080p": (1920, 1080),
}

OUTPUT_VARIANT_NORMAL_ONLY = "normal_only"
OUTPUT_VARIANT_CHOICES = [
    OUTPUT_VARIANT_NORMAL_ONLY,
]


@dataclass
class PipelineConfig:
    """Pipeline 配置数据类"""
    api_key: str = ""
    client_id: str = ""
    auth_config_version: int = AUTH_CONFIG_VERSION
    input_dir: str = ""
    ending_video: str = ""
    ending_folder: str = ""
    timeline_file: str = ""
    duration_max: float = 12.0
    duration_min: float = 1.2
    output_number: int = 60
    clip_count_a: int = 18
    clip_count_b: int = 30
    clip_count_c: int = 12
    episode_start: int = 1
    episode_end: int = 0
    output_dir: str = ""
    user_name: str = "name"
    ffmpeg_path: str = ""
    drama_folder: str = ""
    resume: bool = False
    use_gpu: bool = True
    encode_mode: int = 0
    watermark_enabled: bool = True
    watermark_template_id: str = "default_portrait"
    watermark_template_path: str = ""
    highlight_mode: str = HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY
    asr_language: str = "auto"
    output_resolution_mode: str = OUTPUT_RESOLUTION_SOURCE
    output_resolution_preset: str = "portrait_720p"
    output_width: int = 0
    output_height: int = 0
    output_variant_mode: str = OUTPUT_VARIANT_NORMAL_ONLY
    output_layout_mode: str = "date_flat"
    cleanup_intermediate_files: bool = True
    keep_concat_cache: bool = False
    keep_source_tail_cache: bool = False
    keep_watermark_cache: bool = False
    # Landscape-to-portrait conversion is opt-in.  Keeping it in the desktop
    # config makes every submitted task unambiguous to the backend.
    convert_to_portrait: bool = False
    blur_strength: int = 10
    video_bitrate_min_kbps: int = 3000
    video_bitrate_target_kbps: int = 4000
    video_bitrate_max_kbps: int = 5400
    final_video_bitrate_kbps: int = 4000


class ConfigManager:
    """配置管理器"""

    def __init__(self, config_file: str = None):
        self.config_file = os.path.abspath(config_file or get_runtime_config_path())
        self.config: Optional[PipelineConfig] = None
        self.credentials_reset = False
        self.config_migrated = False

    @staticmethod
    def _filter_config_data(data: dict) -> dict:
        allowed = {field.name for field in fields(PipelineConfig)}
        return {key: value for key, value in data.items() if key in allowed}

    def _migrate_auth_config(self, data: dict) -> dict:
        had_legacy_secrets = any(field_name in data for field_name in LEGACY_SECRET_FIELDS)
        if int(data.get("auth_config_version") or 0) < AUTH_CONFIG_VERSION or had_legacy_secrets:
            data["api_key"] = ""
            data["auth_config_version"] = AUTH_CONFIG_VERSION
            self.credentials_reset = True
        for field_name in LEGACY_SECRET_FIELDS:
            data.pop(field_name, None)
        return data

    def _migrate_highlight_mode(self, data: dict) -> dict:
        legacy_mode = data.get("highlight_mode")
        migrated_mode = LEGACY_HIGHLIGHT_MODE_MAP.get(legacy_mode)
        if migrated_mode:
            data["highlight_mode"] = migrated_mode
            self.config_migrated = True
        if not data.get("ending_folder") and data.get("ending_video"):
            ending_video = str(data.get("ending_video") or "")
            if os.path.isfile(ending_video):
                data["ending_folder"] = os.path.dirname(ending_video)
                data["ending_video"] = ""
                self.config_migrated = True
        if not legacy_mode:
            data["highlight_mode"] = (
                HIGHLIGHT_MODE_TRIM_SOURCE_TAIL_APPEND_ENDING
                if data.get("ending_folder")
                else HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY
            )
            self.config_migrated = True
        return data

    def _migrate_final_video_bitrate(self, data: dict) -> dict:
        if "final_video_bitrate_kbps" not in data:
            data["final_video_bitrate_kbps"] = int(
                data.get("video_bitrate_target_kbps") or 4000
            )
            self.config_migrated = True
        return data

    def load(self) -> PipelineConfig:
        """加载配置"""
        if os.path.exists(self.config_file):
            try:
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.config_migrated = False
                data = self._migrate_auth_config(data)
                data = self._migrate_highlight_mode(data)
                data = self._migrate_final_video_bitrate(data)
                self.config = PipelineConfig(**self._filter_config_data(data))
                if self.credentials_reset or self.config_migrated:
                    self.save(self.config)
                
            except Exception as e:
                print(f"加载配置失败: {e}, 使用默认配置")
                self.config = PipelineConfig()
        else:
            example_file = self.config_file.replace('config.json', 'config.example.json')
            if os.path.exists(example_file):
                try:
                    with open(example_file, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    self.config_migrated = False
                    data = self._migrate_auth_config(data)
                    data = self._migrate_highlight_mode(data)
                    data = self._migrate_final_video_bitrate(data)
                    self.config = PipelineConfig(**self._filter_config_data(data))
                    self.save(self.config)
                except Exception as e:
                    print(f"加载示例配置失败: {e}, 使用默认配置")
                    self.config = PipelineConfig()
            else:
                self.config = PipelineConfig()
        return self.config

    def save(self, config: PipelineConfig) -> bool:
        """保存配置"""
        try:
            with open(self.config_file, 'w', encoding='utf-8') as f:
                json.dump(asdict(config), f, indent=4, ensure_ascii=False)
            self.config = config
            return True
        except Exception as e:
            print(f"保存配置失败: {e}")
            return False

    def validate(self, config: Optional[PipelineConfig] = None) -> tuple:
        """
        验证配置
        返回: (is_valid, error_message)

        Mode matrix:
            A (keep_source_tail_append_ending): needs external_ending
            B (trim_source_tail_append_ending): needs external_ending
            C (keep_source_tail_only): no external_ending required
            D (body_only_to_source_end): no external_ending required
        """
        if config is None:
            config = self.config

        if not config.input_dir:
            return False, "请选择视频输入目录"

        if not os.path.exists(config.input_dir):
            return False, f"输入目录不存在: {config.input_dir}"

        if config.highlight_mode not in HIGHLIGHT_MODE_CHOICES:
            return False, f"高光处理模式必须是 {HIGHLIGHT_MODE_CHOICES} 之一"

        requires_external_ending = config.highlight_mode in {
            HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_APPEND_ENDING,
            HIGHLIGHT_MODE_TRIM_SOURCE_TAIL_APPEND_ENDING,
        }
        if requires_external_ending and not config.ending_folder:
            return False, "当前高光处理模式需要选择外部片尾文件夹"

        if requires_external_ending and not os.path.isdir(config.ending_folder):
            return False, f"片尾文件夹不存在: {config.ending_folder}"
        if requires_external_ending:
            video_exts = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
            if not any(
                os.path.isfile(os.path.join(config.ending_folder, name))
                and os.path.splitext(name)[1].lower() in video_exts
                for name in os.listdir(config.ending_folder)
            ):
                return False, f"片尾文件夹内没有支持的视频文件: {config.ending_folder}"

        if config.duration_max <= config.duration_min:
            return False, "Duration_max 必须大于 Duration_min"

        if config.duration_max <= 0 or config.duration_min <= 0:
            return False, "时长必须大于 0"

        if config.output_number <= 0:
            return False, "输出数量必须大于 0"
        if config.clip_count_a + config.clip_count_b + config.clip_count_c != config.output_number:
            return False, "A/B/C 产出数量之和必须等于准确输出数量"
        if not (800 <= int(config.final_video_bitrate_kbps or 0) <= 50000):
            return False, "最终视频码率必须在 800-50000 kbps 之间"

        valid, message = self._validate_output_resolution(config)
        if not valid:
            return False, message

        if config.output_variant_mode not in OUTPUT_VARIANT_CHOICES:
            return False, f"产出模式必须是 {OUTPUT_VARIANT_CHOICES} 之一"






        return True, ""

    @staticmethod
    def _validate_output_resolution(config: PipelineConfig) -> tuple:
        mode = getattr(config, "output_resolution_mode", OUTPUT_RESOLUTION_SOURCE)
        if mode not in OUTPUT_RESOLUTION_CHOICES:
            return False, f"输出分辨率模式必须是 {OUTPUT_RESOLUTION_CHOICES} 之一"
        if mode == OUTPUT_RESOLUTION_SOURCE:
            return True, ""
        if mode == OUTPUT_RESOLUTION_PRESET:
            preset = getattr(config, "output_resolution_preset", "portrait_720p")
            if preset not in OUTPUT_RESOLUTION_PRESETS:
                return False, f"输出分辨率预设必须是 {list(OUTPUT_RESOLUTION_PRESETS)} 之一"
            return True, ""

        width = int(getattr(config, "output_width", 0) or 0)
        height = int(getattr(config, "output_height", 0) or 0)
        if width <= 0 or height <= 0:
            return False, "输出分辨率宽高必须大于 0"
        if width % 2 or height % 2:
            return False, "输出分辨率宽高必须是偶数"
        if not (180 <= width <= 2160):
            return False, "输出宽度必须在 180-2160 之间"
        if not (320 <= height <= 3840):
            return False, "输出高度必须在 320-3840 之间"
        if width * 16 != height * 9 and width * 9 != height * 16:
            return False, "输出分辨率必须是 9:16 或 16:9，例如 1080x1920、1920x1080"
        return True, ""


def get_default_config() -> PipelineConfig:
    """获取默认配置"""
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if getattr(__import__('sys'), 'frozen', False):
        project_root = os.path.dirname(__import__('sys').executable)
    
    timeline_file = os.path.join(project_root, 'data', 'text.txt')
    
    return PipelineConfig(
        api_key="",
        client_id="",
        auth_config_version=AUTH_CONFIG_VERSION,
        input_dir="",
        ending_video="",
        ending_folder="",
        timeline_file=timeline_file,
        duration_max=8.0,
        duration_min=1.2,
        output_number=60,
        clip_count_a=18,
        clip_count_b=30,
        clip_count_c=12,
        episode_start=1,
        episode_end=0,
        output_dir="",
        user_name="name",
        ffmpeg_path="",
        watermark_enabled=True,
        watermark_template_id="default_portrait",
        watermark_template_path=os.path.join(project_root, "data", "watermark_templates.json"),
        highlight_mode=HIGHLIGHT_MODE_KEEP_SOURCE_TAIL_ONLY,
        output_resolution_mode=OUTPUT_RESOLUTION_SOURCE,
        output_resolution_preset="portrait_720p",
        output_width=0,
        output_height=0,
        output_layout_mode="date_flat",
        cleanup_intermediate_files=True,
        keep_concat_cache=False,
        keep_source_tail_cache=False,
        keep_watermark_cache=False,
        convert_to_portrait=False,
        blur_strength=10,
        final_video_bitrate_kbps=4000,
    )

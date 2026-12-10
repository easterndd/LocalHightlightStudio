"""
多信号融合的高光评分与候选生成。
v2.0: 增加钩子类型分类、3秒钩子强度评分、悬念结尾检测。
"""
from __future__ import annotations
import re
import unicodedata
from functools import lru_cache

from app.core.logging import get_logger
from app.media.scene_detect import SceneSegment
from app.pipeline.types import AsrSegment, AudioPeak, HighlightCandidate, VisionEvent

logger = get_logger(__name__)

# 各信号权重
SIGNAL_WEIGHTS = {
    "visual_action_score": 0.2,
    "audio_energy_score": 0.2,
    "speech_keyword_score": 0.15,
    "object_event_score": 0.15,
    "clip_semantic_score": 0.2,
    "scene_change_bonus": 0.1,
    "end_card_penalty": -0.2,
}

KEYWORDS = (
    # 通用激动词
    "进球", "哇", "太棒了", "漂亮", "绝杀", "欢呼", "amazing", "goal", "wow",
    # 短剧高频钩子词
    "你居然", "不可能", "原来", "秘密", "反转", "没想到", "滚", "吵架",
    "哭", "求你", "不要走", "追", "跑", "打", "真相", "竟然",
)

# ============================================================
# v2.0 钩子类型分类
# ============================================================

# 钩子类型关键词映射
HOOK_KEYWORDS: dict[str, list[str]] = {
    "conflict": ["吵架", "打架", "滚", "你凭什么", "不要脸", "闭嘴", "我恨你", "滚出去",
                 "你怎么敢", "贱人", "不要脸", "闹翻", "翻脸", "决裂", "对峙"],
    "suspense": ["你居然", "原来", "秘密", "不可能", "等等", "真相", "到底是谁", "竟然",
                 "别告诉我", "不可能吧", "难道说", "不会吧", "这怎么可能"],
    "twist": ["没想到", "反转", "竟然是", "万万没想到", "结果是", "谁想到", "居然",
              "想不到", "出人意料", "大跌眼镜"],
    "emotion": ["哭", "求你", "不要走", "对不起", "妈妈", "孩子", "舍不得", "想你",
               "心疼", "舍不得", "别离开", "我爱你", "原谅"],
    "action": ["追", "跑", "打", "快", "冲", "别跑", "站住", "逃", "抓住",
              "危险", "快走", "小心", "闪开"],
}

# 各钩子类型的信号权重偏好
HOOK_SIGNAL_WEIGHTS: dict[str, dict[str, float]] = {
    "conflict": {"audio_energy_score": 0.4, "speech_keyword_score": 0.35, "visual_action_score": 0.15, "scene_change_bonus": 0.1},
    "suspense": {"speech_keyword_score": 0.5, "clip_semantic_score": 0.25, "audio_energy_score": 0.15, "object_event_score": 0.1},
    "twist": {"scene_change_bonus": 0.35, "speech_keyword_score": 0.3, "audio_energy_score": 0.2, "visual_action_score": 0.15},
    "emotion": {"speech_keyword_score": 0.4, "clip_semantic_score": 0.3, "audio_energy_score": 0.2, "object_event_score": 0.1},
    "action": {"visual_action_score": 0.45, "audio_energy_score": 0.3, "object_event_score": 0.15, "scene_change_bonus": 0.1},
}

# 悬念结尾关键词
SUSPENSE_END_KEYWORDS = [
    "等等", "难道", "不会吧", "不可能", "这", "你居然", "原来", "到底",
    "接下来", "难道说", "别走", "不要", "住手", "等等我",
]
_LANGUAGE_HOOKS = {
    "en": {
        "conflict": ("how dare you", "get out", "leave me alone"),
        "suspense": ("the truth", "a secret", "what if", "wait a minute"),
        "twist": ("it turns out", "it was you", "all along"),
        "emotion": ("please don't go", "i love you", "forgive me"),
        "action": ("watch out", "run away", "call the police"),
    },
    "pt": {
        "conflict": ("como você ousa", "cale a boca", "saia daqui"),
        "suspense": ("a verdade", "um segredo", "espere um pouco"),
        "twist": ("foi você", "na verdade", "o tempo todo"),
        "emotion": ("por favor", "não vá embora", "eu te amo"),
        "action": ("cuidado", "chame a polícia", "corra"),
    },
    "es": {
        "conflict": ("cómo te atreves", "cállate", "lárgate"),
        "suspense": ("la verdad", "un secreto", "espera un momento"),
        "twist": ("fuiste tú", "en realidad", "todo este tiempo"),
        "emotion": ("por favor", "no te vayas", "te quiero"),
        "action": ("ten cuidado", "llama a la policía", "corre"),
    },
    "vi": {
        "conflict": ("sao anh dám", "im miệng", "cút đi"),
        "suspense": ("sự thật", "bí mật", "chờ đã"),
        "twist": ("hóa ra", "thì ra", "chính là anh"),
        "emotion": ("xin đừng", "đừng đi", "tha thứ cho tôi"),
        "action": ("cẩn thận", "gọi cảnh sát", "chạy đi"),
    },
    "th": {
        "conflict": ("กล้าดียังไง", "หุบปาก", "ออกไป"),
        "suspense": ("ความจริง", "ความลับ", "เดี๋ยวก่อน"),
        "twist": ("ที่แท้", "เป็นเธอนี่เอง"),
        "emotion": ("ขอร้อง", "อย่าไป", "ฉันรักเธอ"),
        "action": ("ระวัง", "โทรเรียกตำรวจ", "หนีไป"),
    },
}


@lru_cache(maxsize=8192)
def _foreign_cues(text: str, language: str, kind: str | None = None) -> int:
    groups = _LANGUAGE_HOOKS.get(language, {})
    phrases = groups.get(kind, ()) if kind else (phrase for group in groups.values() for phrase in group)
    text = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    text = " ".join(text.split())
    if language == "th":
        return sum(phrase in text for phrase in phrases)
    return sum(bool(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text)) for phrase in phrases)


def _foreign_window(segments, start, end, kind=None):
    return sum(
        _foreign_cues(segment.text, segment.language, kind)
        for segment in segments
        if segment.usable_for_highlight and segment.start < end and segment.end > start
    )
MIN_OUTPUT_CLIPS = 4
MAX_OUTPUT_CLIPS = 8
MIN_CLIP_GAP_SEC = 3.0
DEFAULT_CLIP_WINDOW_SEC = 8.0
MIN_CLIP_DURATION_SEC = 2.0

# 短剧模式参数
SHORT_DRAMA_MIN_CLIPS = 1
SHORT_DRAMA_MAX_CLIPS = 20
SHORT_DRAMA_MIN_GAP_SEC = 2.0

# 长视频模式参数
DEFAULT_MIN_OUTPUT_SEC = 120.0  # 2分钟
DEFAULT_MAX_OUTPUT_SEC = 600.0  # 10分钟
ANCHOR_EXTEND_PADDING_SEC = 15.0  # 每个锚点向前后各扩展15秒
MIN_ANCHOR_DURATION_SEC = 20.0    # 扩展后每个锚点片段最短20秒


def _overlap(start: float, end: float, seg_start: float, seg_end: float) -> float:
    """计算两个区间重叠长度。"""
    left = max(start, seg_start)
    right = min(end, seg_end)
    return max(right - left, 0.0)


def _candidate_time_key(candidate: HighlightCandidate) -> tuple[float, float]:
    return (round(candidate.start, 1), round(candidate.end, 1))


def _score_scene(
    scene: SceneSegment,
    asr_segments: list[AsrSegment],
    vision_events: list[VisionEvent],
    audio_peaks: list[AudioPeak],
) -> HighlightCandidate:
    """计算单个场景的综合得分和信号。"""
    scene_text = " ".join(
        seg.text for seg in asr_segments
        if seg.usable_for_highlight and _overlap(scene.start, scene.end, seg.start, seg.end) > 0.2
    )

    keywords = sum(1 for kw in KEYWORDS if kw.lower() in scene_text.lower())
    keywords += _foreign_window(asr_segments, scene.start, scene.end)
    speech_keyword_score = min(keywords / 3.0, 1.0)

    scene_visions = [v for v in vision_events if scene.start <= v.timestamp <= scene.end]
    object_event_score = min(max((v.confidence for v in scene_visions), default=0.0), 1.0)
    clip_semantic_score = min(max((
        max(
            v.clip_score,
            v.semantic_scores.get("conflict", 0.0),
            v.semantic_scores.get("twist", 0.0),
            v.semantic_scores.get("emotion", 0.0),
        )
        for v in scene_visions
    ), default=0.0), 1.0)
    visual_action_score = min(max((
        max(v.motion_score, v.semantic_scores.get("action", 0.0))
        for v in scene_visions
    ), default=0.0), 1.0)
    end_card_penalty = min(max((1.0 if v.is_end_card else 0.0 for v in scene_visions), default=0.0), 1.0)

    peak_energy = [
        p.energy for p in audio_peaks
        if _overlap(scene.start, scene.end, p.start, p.end) > 0.2
    ]
    audio_energy_score = min(max(peak_energy, default=0.0) * 2.5, 1.0)

    scene_change_bonus = 1.0 if scene.duration <= 8.0 else 0.4

    signals = {
        "visual_action_score": visual_action_score,
        "audio_energy_score": audio_energy_score,
        "speech_keyword_score": speech_keyword_score,
        "object_event_score": object_event_score,
        "clip_semantic_score": clip_semantic_score,
        "scene_change_bonus": scene_change_bonus,
        "end_card_penalty": end_card_penalty,
    }

    score = sum(signals[key] * SIGNAL_WEIGHTS[key] for key in SIGNAL_WEIGHTS) * 100.0
    return HighlightCandidate(
        start=scene.start,
        end=scene.end,
        scene_id=scene.scene_id,
        signals=signals,
        score=round(score, 2),
    )


def _timeline_window_scenes(
    duration_sec: float,
    count: int,
    window_sec: float = DEFAULT_CLIP_WINDOW_SEC,
) -> list[SceneSegment]:
    """在时间轴上均匀生成候选窗口（用于补充候选池）。"""
    if duration_sec <= MIN_CLIP_DURATION_SEC:
        return []

    count = max(count, MIN_OUTPUT_CLIPS)
    window_sec = min(window_sec, max(duration_sec * 0.15, MIN_CLIP_DURATION_SEC))
    stride = max((duration_sec - window_sec) / max(count - 1, 1), MIN_CLIP_GAP_SEC + 0.5)

    scenes = []
    start = 0.0
    idx = 0
    while start < duration_sec - MIN_CLIP_DURATION_SEC and len(scenes) < count + 4:
        end = min(start + window_sec, duration_sec)
        if end - start >= MIN_CLIP_DURATION_SEC:
            scenes.append(SceneSegment(20000 + idx, start, end))
            idx += 1
        start += stride
    return scenes


def _score_scenes(
    scenes: list[SceneSegment],
    asr_segments: list[AsrSegment],
    vision_events: list[VisionEvent],
    audio_peaks: list[AudioPeak],
) -> list[HighlightCandidate]:
    """批量评分场景。"""
    return [
        _score_scene(scene, asr_segments, vision_events, audio_peaks)
        for scene in scenes
        if scene.duration >= MIN_CLIP_DURATION_SEC
    ]


def _dedupe_candidates(candidates: list[HighlightCandidate]) -> list[HighlightCandidate]:
    """去除时间重叠的重复候选，保留高分。"""
    seen = set()
    unique = []
    for cand in sorted(candidates, key=lambda x: x.score, reverse=True):
        key = _candidate_time_key(cand)
        if key in seen:
            continue
        seen.add(key)
        unique.append(cand)
    return unique


def _is_far_enough(candidate: HighlightCandidate, selected: list[HighlightCandidate], min_gap: float = MIN_CLIP_GAP_SEC) -> bool:
    """检查候选是否与已选列表距离足够远。"""
    for item in selected:
        if abs(candidate.start - item.start) < min_gap and abs(candidate.end - item.end) < min_gap:
            return False
        if candidate.start < item.end + min_gap and candidate.end > item.start - min_gap:
            return False
    return True


def _select_candidates(
    candidates: list[HighlightCandidate],
    duration_sec: float,
    max_output_ratio: float,
    *,
    min_clips: int = MIN_OUTPUT_CLIPS,
    max_clips: int = MAX_OUTPUT_CLIPS,
    enforce_budget: bool = True,
    min_gap: float = MIN_CLIP_GAP_SEC,
) -> list[HighlightCandidate]:
    """从候选列表中选择最终高光片段，满足时长预算和间距约束。"""
    ordered = sorted(candidates, key=lambda x: x.score, reverse=True)
    max_total_duration = duration_sec * max_output_ratio
    selected = []
    used_duration = 0.0

    for cand in ordered:
        if len(selected) >= max_clips:
            break
        if not _is_far_enough(cand, selected, min_gap=min_gap):
            continue
        clip_duration = cand.end - cand.start
        if enforce_budget and used_duration + clip_duration > max_total_duration and len(selected) >= min_clips:
            continue
        selected.append(cand)
        used_duration += clip_duration

    if len(selected) < min_clips:
        for cand in ordered:
            if len(selected) >= min_clips:
                break
            if any(_candidate_time_key(cand) == _candidate_time_key(item) for item in selected):
                continue
            if _is_far_enough(cand, selected):
                selected.append(cand)

    return selected


# ============================================================
# 长视频模式：候选片段扩展与合并
# ============================================================

def _merge_overlapping_segments(
    segments: list[HighlightCandidate],
    gap_threshold: float = 3.0,
) -> list[HighlightCandidate]:
    """合并时间上重叠或间距小于 gap_threshold 的片段。"""
    if not segments:
        return []

    merged = [segments[0]]
    for seg in segments[1:]:
        last = merged[-1]
        if seg.start <= last.end + gap_threshold:
            rep = last if last.score >= seg.score else seg
            merged[-1] = HighlightCandidate(
                start=last.start,
                end=max(last.end, seg.end),
                scene_id=rep.scene_id,
                signals=rep.signals,
                score=max(last.score, seg.score),
                rank=min(last.rank or 999, seg.rank or 999),
                narrative_role=rep.narrative_role,
                narrative_title=rep.narrative_title,
                rationale=rep.rationale,
            )
        else:
            merged.append(seg)
    return merged


def _extend_to_target(
    segments: list[HighlightCandidate],
    duration_sec: float,
    target_sec: float,
) -> list[HighlightCandidate]:
    """扩展片段边界直到总时长达到目标。"""
    total = sum(s.end - s.start for s in segments)
    if total >= target_sec:
        return segments

    deficit = target_sec - total
    extend_per_seg = deficit / max(len(segments), 1)
    result = []
    for seg in segments:
        pad_before = extend_per_seg / 2.0
        pad_after = extend_per_seg / 2.0
        new_start = max(0.0, seg.start - pad_before)
        new_end = min(duration_sec, seg.end + pad_after)
        result.append(HighlightCandidate(
            start=round(new_start, 2),
            end=round(new_end, 2),
            scene_id=seg.scene_id,
            signals=seg.signals,
            score=seg.score,
            rank=seg.rank,
            narrative_role=seg.narrative_role,
            narrative_title=seg.narrative_title,
            rationale=seg.rationale,
        ))

    result.sort(key=lambda x: x.start)
    return _merge_overlapping_segments(result, gap_threshold=3.0)


def _trim_to_target(
    segments: list[HighlightCandidate],
    target_sec: float,
) -> list[HighlightCandidate]:
    """从低分片段开始裁剪，直到总时长不超过目标。"""
    total = sum(s.end - s.start for s in segments)
    if total <= target_sec:
        return segments

    by_score = sorted(range(len(segments)), key=lambda i: segments[i].score)

    result = [HighlightCandidate(
        start=s.start, end=s.end, scene_id=s.scene_id,
        signals=s.signals, score=s.score, rank=s.rank,
        narrative_role=s.narrative_role, narrative_title=s.narrative_title,
        rationale=s.rationale,
    ) for s in segments]

    for idx in by_score:
        if total <= target_sec:
            break
        seg = result[idx]
        excess = total - target_sec
        seg_duration = seg.end - seg.start
        trim = min(excess, max(seg_duration - MIN_CLIP_DURATION_SEC, 0))
        if trim > 0:
            result[idx] = HighlightCandidate(
                start=seg.start,
                end=round(seg.end - trim, 2),
                scene_id=seg.scene_id,
                signals=seg.signals,
                score=seg.score,
                rank=seg.rank,
                narrative_role=seg.narrative_role,
                narrative_title=seg.narrative_title,
                rationale=seg.rationale,
            )
            total -= trim

    return result


def expand_candidates_to_duration(
    candidates: list[HighlightCandidate],
    duration_sec: float,
    target_min_sec: float = DEFAULT_MIN_OUTPUT_SEC,
    target_max_sec: float = DEFAULT_MAX_OUTPUT_SEC,
) -> list[HighlightCandidate]:
    """
    将高光锚点扩展为长片段，使总时长符合用户设定的范围。

    策略：
    1. 按 score 排序选 top-N 个锚点
    2. 每个锚点向前后扩展（每个扩展约20-40秒）
    3. 合并时间上重叠或相邻的扩展片段
    4. 若总时长不足 target_min_sec，继续扩展或增加锚点
    5. 若总时长超过 target_max_sec，从低分锚点开始裁剪
    """
    if not candidates:
        return candidates
    if duration_sec > 0 and duration_sec < target_min_sec * 2:
        logger.info(
            "candidate_duration_expand_skipped_short_source",
            duration=round(duration_sec, 2),
            target_min=round(target_min_sec, 2),
        )
        return candidates

    sorted_candidates = sorted(candidates, key=lambda x: x.score, reverse=True)

    # 估算锚点数：目标总时长 / 单锚点平均时长(30秒)
    avg_anchor_sec = 30.0
    target_avg = (target_min_sec + target_max_sec) / 2.0
    anchor_count = max(4, min(int(target_avg / avg_anchor_sec) + 1, 12))

    anchors = sorted_candidates[:anchor_count]

    # 扩展每个锚点
    expanded = []
    for cand in anchors:
        anchor_duration = cand.end - cand.start
        needed = max(MIN_ANCHOR_DURATION_SEC - anchor_duration, 0)
        pad_before = needed / 2.0 + ANCHOR_EXTEND_PADDING_SEC
        pad_after = needed / 2.0 + ANCHOR_EXTEND_PADDING_SEC

        new_start = max(0.0, cand.start - pad_before)
        new_end = min(duration_sec, cand.end + pad_after)

        expanded.append(HighlightCandidate(
            start=round(new_start, 2),
            end=round(new_end, 2),
            scene_id=cand.scene_id,
            signals=cand.signals,
            score=cand.score,
            rank=cand.rank,
            narrative_role=cand.narrative_role,
            narrative_title=cand.narrative_title,
            rationale=cand.rationale,
        ))

    # 按时间排序并合并重叠/相邻片段
    expanded.sort(key=lambda x: x.start)
    merged = _merge_overlapping_segments(expanded, gap_threshold=3.0)

    # 调整总时长至目标范围
    total = sum(c.end - c.start for c in merged)

    if total < target_min_sec:
        merged = _extend_to_target(merged, duration_sec, target_min_sec)
    elif total > target_max_sec:
        merged = _trim_to_target(merged, target_max_sec)

    return merged


def build_candidates(
    scenes: list[SceneSegment],
    asr_segments: list[AsrSegment],
    vision_events: list[VisionEvent],
    audio_peaks: list[AudioPeak],
    duration_sec: float,
    max_output_ratio: float,
    target_min_sec: float = DEFAULT_MIN_OUTPUT_SEC,
    target_max_sec: float = DEFAULT_MAX_OUTPUT_SEC,
    short_drama_mode: bool = True,
) -> list[HighlightCandidate]:
    """
    构建候选片段列表。
    short_drama_mode=True（默认）: 短剧模式，保持每个候选独立，不扩展为长片段。
    short_drama_mode=False: 长视频模式，扩展合并为长片段。
    """
    scored = _score_scenes(scenes, asr_segments, vision_events, audio_peaks)
    if len(scored) < MIN_OUTPUT_CLIPS:
        extra_scenes = _timeline_window_scenes(duration_sec, MIN_OUTPUT_CLIPS + 2)
        scored.extend(_score_scenes(extra_scenes, asr_segments, vision_events, audio_peaks))

    scored = _dedupe_candidates(scored)

    if short_drama_mode:
        # 短剧模式：选更多短片段，间距要求更小
        selected = _select_candidates(
            scored,
            duration_sec,
            max_output_ratio,
            min_clips=SHORT_DRAMA_MIN_CLIPS,
            max_clips=SHORT_DRAMA_MAX_CLIPS,
            enforce_budget=False,  # 不限制时长预算
            min_gap=SHORT_DRAMA_MIN_GAP_SEC,
        )
        if len(selected) < SHORT_DRAMA_MIN_CLIPS:
            # 补充时间轴窗口候选
            extra_scenes = _timeline_window_scenes(duration_sec, SHORT_DRAMA_MIN_CLIPS + 4)
            scored.extend(_score_scenes(extra_scenes, asr_segments, vision_events, audio_peaks))
            scored = _dedupe_candidates(scored)
            selected = _select_candidates(
                scored,
                duration_sec,
                max_output_ratio,
                min_clips=SHORT_DRAMA_MIN_CLIPS,
                max_clips=SHORT_DRAMA_MAX_CLIPS,
                enforce_budget=False,
                min_gap=SHORT_DRAMA_MIN_GAP_SEC,
            )
        # v3.0: 扩展锚点到目标时长范围
        if target_min_sec > 0 and target_max_sec > 0:
            expanded = expand_candidates_to_duration(
                selected,
                duration_sec,
                target_min_sec=target_min_sec,
                target_max_sec=target_max_sec,
            )
            if expanded:
                return expanded
        return selected

    # 长视频模式：原有逻辑
    selected = _select_candidates(
        scored,
        duration_sec,
        max_output_ratio,
        min_clips=MIN_OUTPUT_CLIPS,
        max_clips=MAX_OUTPUT_CLIPS,
        enforce_budget=True,
    )
    if len(selected) < MIN_OUTPUT_CLIPS:
        selected = _select_candidates(
            scored,
            duration_sec,
            max_output_ratio,
            min_clips=MIN_OUTPUT_CLIPS,
            max_clips=MAX_OUTPUT_CLIPS,
            enforce_budget=False,
        )

    base = selected or scored[:min(MAX_OUTPUT_CLIPS, max(MIN_OUTPUT_CLIPS, 3))]

    if short_drama_mode:
        # 短剧模式：保持每个候选独立，直接返回
        return base

    # 长视频模式：扩展为长片段
    expanded = expand_candidates_to_duration(
        base,
        duration_sec,
        target_min_sec=target_min_sec,
        target_max_sec=target_max_sec,
    )

    return expanded if expanded else base


def expand_candidate_pool(
    candidates: list[HighlightCandidate],
    duration_sec: float,
    asr_segments: list[AsrSegment],
    vision_events: list[VisionEvent],
    audio_peaks: list[AudioPeak],
    *,
    min_pool_size: int = MIN_OUTPUT_CLIPS,
) -> list[HighlightCandidate]:
    """扩展候选池至至少 min_pool_size 个。"""
    pool = _dedupe_candidates(candidates)
    if len(pool) >= min_pool_size:
        return pool
    extra_scenes = _timeline_window_scenes(duration_sec, min_pool_size + 2)
    pool.extend(_score_scenes(extra_scenes, asr_segments, vision_events, audio_peaks))
    return _dedupe_candidates(pool)


def supplement_story_candidates(
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    vision_events: list[VisionEvent],
    audio_peaks: list[AudioPeak],
    episode_time_map: list[tuple[float, float, int]],
    duration_sec: float,
) -> list[HighlightCandidate]:
    """Keep independent dialogue and action anchors that scene merging can hide."""
    dialogue_cues = {
        "住手", "放开", "别碰", "给我上", "躲在", "身后", "小心", "快走", "求求",
        "真相", "承认", "身份", "亲生", "其实", "怎么敢", "你敢", "怎么回事",
        "抵债", "讨债", "骗了", "欺骗", "背叛", "夺走", "揭穿",
    }
    dialogue_cues.update(phrase for phrases in HOOK_KEYWORDS.values() for phrase in phrases if len(phrase) >= 2)
    speech = [(seg.start, seg.end, sum(cue in seg.text.lower() for cue in dialogue_cues)
               + _foreign_cues(seg.text, seg.language))
              for seg in asr_segments if seg.usable_for_highlight]
    motion = [(event.timestamp, event.motion_score) for event in vision_events
              if not event.is_end_card and event.motion_score >= 0.28]
    episode_ranges = episode_time_map or [(0.0, duration_sec, 0)]
    result = list(candidates)
    scene_id = -40000
    for episode_start, episode_end, _ in episode_ranges:
        shortlist = []
        for start, end, hits in speech:
            if episode_start <= start < episode_end and hits:
                shortlist.append((start, max(start + 7.0, end + 3.0), 8.0 + min(6.0, hits * 2.0), "dialogue_anchor"))
        for timestamp, strength in motion:
            if episode_start <= timestamp < episode_end:
                shortlist.append((timestamp - 2.0, timestamp + 7.0, strength * 9.0, "action_anchor"))

        independent: list[HighlightCandidate] = []
        for start, end, bonus, signal in shortlist:
            scene_id -= 1
            start = max(float(episode_start), start)
            end = min(float(episode_end), end)
            if end - start < MIN_CLIP_DURATION_SEC:
                continue
            anchor = _score_scene(SceneSegment(scene_id, start, end), asr_segments, vision_events, audio_peaks)
            anchor.signals[signal] = round(bonus / 14.0, 3)
            anchor.score = round(min(100.0, anchor.score + bonus), 2)
            independent.append(anchor)

        kept: list[HighlightCandidate] = []
        for anchor in sorted(independent, key=lambda item: item.score, reverse=True):
            if any(abs(anchor.start - previous.start) < 9.0 for previous in kept):
                continue
            kept.append(anchor)
            if len(kept) >= max(2, min(8, round((episode_end - episode_start) / 25.0))):
                break
        result.extend(kept)
    return _dedupe_candidates(result)


# ============================================================
# v2.0 钩子类型分类与强度评估
# ============================================================

def classify_hook_type(
    candidate: HighlightCandidate,
    asr_segments: list[AsrSegment],
) -> str:
    """
    根据 ASR 文本关键词和信号特征，分类钩子类型。
    返回 hook_type 字符串 (conflict/suspense/twist/emotion/action)。
    """
    # 获取候选时间范围内的 ASR 文本
    scene_text = " ".join(
        seg.text for seg in asr_segments
        if seg.usable_for_highlight and not (seg.end < candidate.start or seg.start > candidate.end)
    ).lower()

    # 统计各钩子类型的关键词匹配数
    type_scores: dict[str, float] = {}
    for hook_type, keywords in HOOK_KEYWORDS.items():
        keyword_count = sum(1 for kw in keywords if kw in scene_text)
        keyword_count += _foreign_window(asr_segments, candidate.start, candidate.end, hook_type)
        # 同时考虑信号权重偏好
        signal_score = 0.0
        weights = HOOK_SIGNAL_WEIGHTS.get(hook_type, {})
        for signal_key, weight in weights.items():
            signal_score += candidate.signals.get(signal_key, 0.0) * weight
        type_scores[hook_type] = keyword_count * 10.0 + signal_score * 100.0

    if not type_scores:
        return "suspense"  # 默认

    best_type = max(type_scores, key=type_scores.get)
    return best_type


def compute_3s_hook_strength(
    candidate: HighlightCandidate,
    asr_segments: list[AsrSegment],
    audio_peaks: list[AudioPeak],
) -> float:
    """
    评估前3秒是否有强吸引点。
    返回 0.0~1.0 的强度分数。
    """
    first_3s_end = candidate.start + 3.0

    # 1. 前3秒内的ASR关键词密度
    early_text = " ".join(
        seg.text for seg in asr_segments
        if seg.usable_for_highlight and seg.start < first_3s_end and seg.end > candidate.start
    ).lower()

    all_keywords = []
    for keywords in HOOK_KEYWORDS.values():
        all_keywords.extend(keywords)

    keyword_hits = sum(1 for kw in all_keywords if kw in early_text)
    keyword_hits += _foreign_window(asr_segments, candidate.start, first_3s_end)
    keyword_score = min(keyword_hits / 2.0, 1.0)

    # 2. 前3秒内的音频能量
    early_peaks = [
        p.energy for p in audio_peaks
        if p.start < first_3s_end and p.end > candidate.start
    ]
    energy_score = min(max(early_peaks, default=0.0) * 2.5, 1.0)

    # 3. 综合评分（关键词权重更高）
    return min(keyword_score * 0.65 + energy_score * 0.35, 1.0)


def check_suspense_ending(
    candidate: HighlightCandidate,
    asr_segments: list[AsrSegment],
) -> bool:
    """
    判断片段结尾是否处于悬念点。
    检查片段最后2秒的ASR文本是否包含悬念关键词。
    """
    last_2s_start = candidate.end - 2.0

    ending_text = " ".join(
        seg.text for seg in asr_segments
        if seg.usable_for_highlight and seg.end > last_2s_start and seg.start < candidate.end
    ).lower()

    return any(kw in ending_text for kw in SUSPENSE_END_KEYWORDS) or bool(
        _foreign_window(asr_segments, last_2s_start, candidate.end, "suspense")
    )

"""
DeepSeek API 提供者：高光精排、叙事角色分配和标题生成。
"""
from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx

from app.core.logging import get_logger
from app.pipeline.types import AsrSegment, HighlightCandidate
from shared.protocol.schemas import AppConfig, NarrativeRole

logger = get_logger(__name__)

ROLE_ORDER = [NarrativeRole.HOOK, NarrativeRole.TRANSITION, NarrativeRole.CLIMAX, NarrativeRole.OUTRO]
ROLE_FALLBACK_TITLES = {
    NarrativeRole.HOOK: "开场精彩瞬间",
    NarrativeRole.TRANSITION: "过渡关键片段",
    NarrativeRole.CLIMAX: "高潮核心画面",
    NarrativeRole.OUTRO: "收尾总结片段",
}
MIN_KEY_LENGTH = 20
TARGET_RANKED_CLIPS = 12
MAX_RANKED_CLIPS = 12
MIN_CLIP_GAP_SEC = 3.0


def normalize_api_key(api_key: str) -> str:
    """清理 API Key 中的不可见字符。"""
    return api_key.strip().replace("\u200b", "").replace("\ufeff", "")


async def validate_deepseek_api_key(base_url: str, api_key: str) -> tuple[bool, str]:
    """
    校验 DeepSeek API Key 是否有效（调用 /user/balance 接口）。
    返回 (是否有效, 错误信息)。
    """
    key = normalize_api_key(api_key)
    if not key:
        return True, "empty"  # 空 Key 视为跳过校验

    if not key.startswith("sk-"):
        return False, "API Key 格式应以 sk- 开头，请粘贴完整密钥"

    if len(key) < MIN_KEY_LENGTH:
        return False, f"API Key 长度异常（当前 {len(key)} 字符），请确认已粘贴完整密钥"

    url = f"{base_url.rstrip('/')}/user/balance"
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.get(url, headers={"Authorization": f"Bearer {key}"})
            if response.status_code == 401:
                return False, "DeepSeek 认证失败：该 API Key 无效或已失效。请重新创建。"
            if response.status_code >= 400:
                return False, f"DeepSeek 校验失败（HTTP {response.status_code}）：{response.text[:240]}"
            payload = response.json()
            if payload.get("is_available") is False:
                return False, "DeepSeek 账户当前无可用余额，请先充值"
            return True, "ok"
    except httpx.HTTPError as exc:
        return False, f"无法连接 DeepSeek API（{url}）：{exc}"


async def rank_highlights_with_deepseek(
    config: AppConfig,
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    video_stem: str,
    duration_sec: float = 0.0,
    drama_synopsis: str = "",
    drama_name: str = "",
) -> list[HighlightCandidate]:
    """
    调用 DeepSeek 对候选片段进行精排，返回排序后的列表（包含叙事角色和标题）。
    v2.0: 支持剧简介上下文，输出钩子类型和钩子标题。
    """
    if not candidates:
        return []

    # DeepSeek 负责提供高质量种子候选，最终准确数量由渲染计划补齐。
    requested_count = max(1, min(int(getattr(config, "output_number", TARGET_RANKED_CLIPS) or 1), MAX_RANKED_CLIPS))
    candidate_pool = _ensure_candidate_pool(
        candidates,
        asr_segments,
        duration_sec,
        target_count=requested_count,
    )

    api_key = normalize_api_key(config.deepseek_api_key)
    if not api_key:
        # 无 API Key，使用规则排序
        return _pad_ranked_clips(
            _fallback_rank(candidate_pool, asr_segments, "未配置 DeepSeek API Key"),
            candidate_pool,
            asr_segments,
            duration_sec,
            target_count=requested_count,
        )

    # 给精排留出筛选空间，输出种子数量仍受原有上限控制。
    shortlist_limit = max(8, requested_count * 2)
    spacing = duration_sec / (shortlist_limit * 2) if duration_sec > 0 else 0.0
    shortlist: list[HighlightCandidate] = []
    deferred = []
    for candidate in candidate_pool:
        if any(abs(candidate.start - earlier.start) < spacing for earlier in shortlist):
            deferred.append(candidate)
            continue
        shortlist.append(candidate)
        if len(shortlist) == shortlist_limit:
            break
    shortlist.extend(deferred[:shortlist_limit - len(shortlist)])
    payload_candidates = []
    for idx, cand in enumerate(shortlist):
        dialogue = [
            seg for seg in asr_segments
            if seg.usable_for_highlight and seg.end > cand.start and seg.start < cand.end
        ]
        text = " ".join(seg.text for seg in dialogue)
        payload_candidates.append({
            "id": idx,
            "start": round(cand.start, 2),
            "end": round(cand.end, 2),
            "score": cand.score,
            "subtitle": text[:200],
            "opening_dialogue": " ".join(seg.text for seg in dialogue if seg.start < cand.start + 3.0)[:90],
            "ending_dialogue": " ".join(seg.text for seg in dialogue if seg.end > cand.end - 4.0)[-90:],
            "opening_hook_score": cand.hook_strength_3s,
            "suspense_ending_hint": cand.is_suspense_end,
            "signals": cand.signals,
        })

    # v2.0 短剧专用 prompt
    drama_context = ""
    if drama_synopsis:
        drama_context = f"\n剧情简介：{drama_synopsis[:500]}"

    prompt = (
        "你是短剧信息流推广剪辑师。根据候选片段信息，输出 JSON 对象，格式为 {\"items\":[...]}，"
        f"items 中每个元素包含 id, rank, role(hook/climax/transition/outro), "
        f"hook_type(conflict/suspense/twist/emotion/action), narrative_title(5-15字中文钩子标题), "
        f"is_suspense_end(true/false), rationale。"
        f"候选数量={len(payload_candidates)}；必须输出 {min(requested_count, len(payload_candidates))} 个不同 id 的片段。"
        "每项都是独立成片的候选，rank=1 代表最优先交付。优先选择前三秒能交代冲突或提出悬念、正文有清楚的动作或因果、结尾有结果或悬念的片段。"
        "参考开头和结尾的对白判断片段是否成立。低声对白中的反转或揭露也可优先，参考分数仅用于辅助判断。标题与理由必须依据已有证据。"
        "hook_type 必须准确分类：conflict(争吵对峙)、suspense(悬念揭秘)、twist(反转)、emotion(情感)、action(动作追逐)。"
        "narrative_title 要吸引眼球、制造悬念，如'他居然背叛了全家人！'。"
        "is_suspense_end 为 true 表示该片段结尾处于剧情关键悬念点，适合做切片结尾。"
        "\n\n【跨视频多样性要求】多个视频之间必须讲述不同的故事线，避免剧情雷同："
        "1. 每个视频应聚焦于一条完整连贯的故事线，不要同时讲几件不同的事；"
        "2. 不同视频应覆盖不同的角色冲突、情感弧线或剧情转折，避免多个视频讲同一段剧情；"
        "3. 在 rationale 中说明该片段的核心故事线是什么，为什么与其他片段不重复；"
        "4. 优先选择剧情转折点、冲突爆发点和情感高潮，这些是独立的高光故事起点。"
        f"\n剧名: {drama_name or video_stem}。{drama_context}"
        f" 候选: {json.dumps(payload_candidates, ensure_ascii=False)}"
    )

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            response = await client.post(
                f"{config.deepseek_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.deepseek_model,
                    "messages": [
                        {"role": "system", "content": "只返回 JSON 对象，不要 Markdown 代码块。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.4,
                    "response_format": {"type": "json_object"},
                },
            )
            if response.status_code == 401:
                reason = "DeepSeek API Key 无效或已失效"
                logger.warning("deepseek_rank_failed", status=401, reason=reason)
                return _pad_ranked_clips(
                    _fallback_rank(candidate_pool, asr_segments, reason),
                    candidate_pool,
                    asr_segments,
                    duration_sec,
                    target_count=requested_count,
                )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            ranked = _parse_rank_response(content)
            result = _apply_ranking(shortlist, ranked, asr_segments)
            if result and not result[0].rationale.startswith("规则排序回退"):
                return _pad_ranked_clips(
                    result,
                    candidate_pool,
                    asr_segments,
                    duration_sec,
                    target_count=requested_count,
                )
            # 解析结果无效，回退
            return _pad_ranked_clips(
                _fallback_rank(candidate_pool, asr_segments, "DeepSeek 返回结果无法解析"),
                candidate_pool,
                asr_segments,
                duration_sec,
                target_count=requested_count,
            )
    except httpx.HTTPStatusError as exc:
        reason = f"DeepSeek HTTP {exc.response.status_code}: {exc.response.text[:180]}"
        logger.warning("deepseek_rank_failed", error=reason)
        return _pad_ranked_clips(
            _fallback_rank(candidate_pool, asr_segments, reason),
            candidate_pool,
            asr_segments,
            duration_sec,
            target_count=requested_count,
        )
    except Exception as exc:
        reason = f"DeepSeek 调用异常: {exc}"
        logger.warning("deepseek_rank_failed", error=reason)
        return _pad_ranked_clips(
            _fallback_rank(candidate_pool, asr_segments, reason),
            candidate_pool,
            asr_segments,
            duration_sec,
            target_count=requested_count,
        )


def _candidate_key(candidate: HighlightCandidate) -> tuple[float, float]:
    return (round(candidate.start, 2), round(candidate.end, 2))


def _ensure_candidate_pool(
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    duration_sec: float,
    target_count: int = TARGET_RANKED_CLIPS,
) -> list[HighlightCandidate]:
    """
    确保候选池至少有 TARGET_RANKED_CLIPS 个，不足时按时间轴均匀补位。
    """
    target_count = max(1, min(int(target_count or 1), MAX_RANKED_CLIPS))
    pool = list(candidates)
    if len(pool) >= target_count or duration_sec <= 0:
        return pool

    used = {_candidate_key(item) for item in pool}
    stride = max(duration_sec / (target_count + 1), MIN_CLIP_GAP_SEC + 1.0)
    window = min(8.0, max(duration_sec * 0.12, 3.0))

    start = 0.0
    idx = 0
    while len(pool) < target_count and start < duration_sec - 2.0:
        end = min(start + window, duration_sec)
        key = (round(start, 2), round(end, 2))
        if key not in used and end - start >= 2.0:
            role_idx = len(pool)
            role = ROLE_ORDER[min(role_idx, len(ROLE_ORDER) - 1)]
            text = " ".join(seg.text for seg in asr_segments if seg.usable_for_highlight and not (seg.end < start or seg.start > end)).strip()
            pool.append(HighlightCandidate(
                start=start,
                end=end,
                scene_id=-3000 - idx,
                signals={"timeline_fill": 0.5},
                score=max(35.0, 55.0 - role_idx * 2.0),
                narrative_role=role,
                narrative_title=text[:10] if text else ROLE_FALLBACK_TITLES[role],
                rationale="时间轴补位候选",
            ))
            used.add(key)
        start += stride
        idx += 1
    return pool


def _pad_ranked_clips(
    ranked: list[HighlightCandidate],
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    duration_sec: float = 0.0,
    target_count: int = TARGET_RANKED_CLIPS,
) -> list[HighlightCandidate]:
    """
    若排序后的候选不足目标数量，从候选池中按高分补位。
    """
    candidate_pool = _ensure_candidate_pool(
        candidates,
        asr_segments,
        duration_sec,
        target_count=target_count,
    )
    target = min(max(1, int(target_count or 1)), len(candidate_pool), MAX_RANKED_CLIPS)
    if len(ranked) >= target:
        return ranked[:target]

    used = {_candidate_key(item) for item in ranked}
    ordered = sorted(candidate_pool, key=lambda item: item.score, reverse=True)
    next_rank = len(ranked) + 1

    for cand in ordered:
        if len(ranked) >= target:
            break
        key = _candidate_key(cand)
        if key in used:
            continue
        role = ROLE_ORDER[min(len(ranked), len(ROLE_ORDER) - 1)]
        text = " ".join(seg.text for seg in asr_segments if seg.usable_for_highlight and not (seg.end < cand.start or seg.start > cand.end)).strip()
        title = text[:10] if text else ROLE_FALLBACK_TITLES[role]
        ranked.append(replace(
            cand,
            rank=next_rank,
            narrative_role=role,
            narrative_title=title,
            rationale="高分候选补位",
        ))
        used.add(key)
        next_rank += 1
    return ranked


def _parse_rank_response(content: str) -> list[dict[str, Any]]:
    """解析 DeepSeek 返回的 JSON，提取 items 列表。"""
    text = content.strip()
    # 去除可能的 Markdown 代码块
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            # 尝试常见 key
            for key in ["items", "ranked", "highlights", "clips", "data"]:
                value = parsed.get(key)
                if isinstance(value, list):
                    return value
            # 如果字典的键都是数字索引，则当作列表
            if parsed and not all(isinstance(k, str) for k in parsed.keys()):
                return [parsed]
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        # 尝试从文本中提取第一个 JSON 数组
        start = text.find("[")
        end = text.rfind("]")
        if start >= 0 and end > start:
            try:
                data = json.loads(text[start:end + 1])
                if isinstance(data, list):
                    return data
            except json.JSONDecodeError:
                pass
    return []


def _apply_ranking(
    candidates: list[HighlightCandidate],
    ranked_payload: list[dict[str, Any]],
    asr_segments: list[AsrSegment],
) -> list[HighlightCandidate]:
    """将 DeepSeek 返回的排名应用到候选对象上（v2.0 含 hook_type 和 title_text）。"""
    if not ranked_payload:
        return _fallback_rank(candidates, asr_segments, "DeepSeek 返回空列表")

    by_index = dict(enumerate(candidates))
    ranked = []
    for item in sorted(ranked_payload, key=lambda x: int(x.get("rank", 999))):
        cand_id = int(item.get("id", -1))
        base = by_index.pop(cand_id, None)
        if not base:
            continue
        role_raw = str(item.get("role", "climax"))
        try:
            role = NarrativeRole(role_raw)
        except ValueError:
            role = NarrativeRole.CLIMAX

        # v2.0 解析钩子类型
        hook_type_raw = str(item.get("hook_type", "")).lower()
        valid_hook_types = {"conflict", "suspense", "twist", "emotion", "action"}
        hook_type = hook_type_raw if hook_type_raw in valid_hook_types else base.hook_type

        # v2.0 解析悬念结尾标记
        is_suspense_end = item.get("is_suspense_end")
        if not isinstance(is_suspense_end, bool):
            is_suspense_end = base.is_suspense_end

        ranked.append(replace(
            base,
            rank=len(ranked) + 1,
            narrative_role=role,
            narrative_title=str(item.get("narrative_title") or ROLE_FALLBACK_TITLES[role]),
            rationale=str(item.get("rationale") or "DeepSeek 精排"),
            hook_type=hook_type,
            is_suspense_end=is_suspense_end,
            title_text=str(item.get("narrative_title") or ""),
        ))
    return ranked or _fallback_rank(candidates, asr_segments, "DeepSeek 返回的 id 无法匹配候选")


def _fallback_rank(
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    reason: str,
) -> list[HighlightCandidate]:
    """规则排序回退：按分数降序，确保时间分散，分配固定角色。"""
    ordered = sorted(candidates, key=lambda item: item.score, reverse=True)
    ranked = []
    used_ranges: list[tuple[float, float]] = []

    for cand in ordered:
        if len(ranked) >= MAX_RANKED_CLIPS:
            break
        # 确保时间分散，避免选取过于接近的片段
        too_close = False
        for used_start, used_end in used_ranges:
            overlap_start = max(cand.start, used_start)
            overlap_end = min(cand.end, used_end)
            overlap = max(0, overlap_end - overlap_start)
            cand_dur = cand.end - cand.start
            if cand_dur > 0 and overlap / cand_dur > 0.5:
                too_close = True
                break
            if abs(cand.start - used_end) < 60.0:
                too_close = True
                break
        if too_close:
            continue

        idx = len(ranked)
        role = ROLE_ORDER[min(idx, len(ROLE_ORDER) - 1)]
        text = " ".join(seg.text for seg in asr_segments if seg.usable_for_highlight and not (seg.end < cand.start or seg.start > cand.end)).strip()
        title = text[:10] if text else ROLE_FALLBACK_TITLES[role]
        ranked.append(replace(
            cand,
            rank=idx + 1,
            narrative_role=role,
            narrative_title=title,
            rationale=f"规则排序回退：{reason}",
        ))
        used_ranges.append((cand.start, cand.end))

    # 如果分散选择不够，补充高分候选
    if len(ranked) < min(MAX_RANKED_CLIPS, len(ordered)):
        for cand in ordered:
            if len(ranked) >= MAX_RANKED_CLIPS:
                break
            if any(r.start == cand.start and r.end == cand.end for r in ranked):
                continue
            idx = len(ranked)
            role = ROLE_ORDER[min(idx, len(ROLE_ORDER) - 1)]
            text = " ".join(seg.text for seg in asr_segments if seg.usable_for_highlight and not (seg.end < cand.start or seg.start > cand.end)).strip()
            title = text[:10] if text else ROLE_FALLBACK_TITLES[role]
            ranked.append(replace(
                cand,
                rank=idx + 1,
                narrative_role=role,
                narrative_title=title,
                rationale=f"规则排序回退：{reason}",
            ))

    return ranked


# ============================================================
# v2.0 钩子文案生成
# ============================================================

async def generate_hook_copy(
    config: AppConfig,
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    drama_synopsis: str,
    drama_name: str,
) -> list[dict[str, str]]:
    """
    批量为切片生成钩子文案：标题、描述、钩子话术。
    返回 [{title_text, desc_text, hook_phrase}]，与 candidates 一一对应。
    """
    if not candidates:
        return []

    api_key = normalize_api_key(config.deepseek_api_key)
    if not api_key:
        return _fallback_hook_copy(candidates, asr_segments, drama_name)

    # 准备片段摘要
    clip_summaries = []
    for idx, cand in enumerate(candidates[:12]):
        text = " ".join(
            seg.text for seg in asr_segments
            if seg.usable_for_highlight and not (seg.end < cand.start or seg.start > cand.end)
        )
        clip_summaries.append({
            "id": idx,
            "hook_type": cand.hook_type or "suspense",
            "subtitle": text[:150],
            "narrative_title": cand.narrative_title,
        })

    drama_context = f"\n剧情简介：{drama_synopsis[:300]}" if drama_synopsis else ""

    prompt = (
        "你是短剧信息流推广文案高手。为每个切片生成投放文案，输出 JSON 对象，格式为 {\"items\":[...]}，"
        f"items 中每个元素包含 id, title_text(5-15字吸引眼球的标题), "
        f"desc_text(30-50字补充悬念的描述), hook_phrase(结尾引导语如'点击看全集→')。"
        f"剧名: {drama_name}。{drama_context}"
        f" 切片列表: {json.dumps(clip_summaries, ensure_ascii=False)}"
    )

    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{config.deepseek_base_url.rstrip('/')}/chat/completions",
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": config.deepseek_model,
                    "messages": [
                        {"role": "system", "content": "只返回 JSON 对象，不要 Markdown 代码块。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.7,
                    "response_format": {"type": "json_object"},
                },
            )
            if response.status_code != 200:
                logger.warning("hook_copy_api_failed", status=response.status_code)
                return _fallback_hook_copy(candidates, asr_segments, drama_name)

            content = response.json()["choices"][0]["message"]["content"]
            parsed = _parse_hook_copy_response(content, len(candidates))
            return parsed

    except Exception as exc:
        logger.warning("hook_copy_failed", error=str(exc))
        return _fallback_hook_copy(candidates, asr_segments, drama_name)


def _parse_hook_copy_response(content: str, expected_count: int) -> list[dict[str, str]]:
    """解析钩子文案生成结果。"""
    text = content.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if text.startswith("json"):
            text = text[4:].strip()

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            for key in ["items", "copies", "data", "results"]:
                value = parsed.get(key)
                if isinstance(value, list):
                    result = []
                    for item in value[:expected_count]:
                        result.append({
                            "title_text": str(item.get("title_text", "")),
                            "desc_text": str(item.get("desc_text", "")),
                            "hook_phrase": str(item.get("hook_phrase", "")),
                        })
                    return result
        if isinstance(parsed, list):
            result = []
            for item in parsed[:expected_count]:
                result.append({
                    "title_text": str(item.get("title_text", "")),
                    "desc_text": str(item.get("desc_text", "")),
                    "hook_phrase": str(item.get("hook_phrase", "")),
                })
            return result
    except json.JSONDecodeError:
        pass

    return [{"title_text": "", "desc_text": "", "hook_phrase": ""} for _ in range(expected_count)]


def _fallback_hook_copy(
    candidates: list[HighlightCandidate],
    asr_segments: list[AsrSegment],
    drama_name: str,
) -> list[dict[str, str]]:
    """规则回退：使用 ASR 文本截取 + 模板话术生成文案。"""
    from app.services.hook_templates import get_hook_phrase, get_title_template

    results = []
    for idx, cand in enumerate(candidates):
        # 从 ASR 文本截取标题
        text = " ".join(
            seg.text for seg in asr_segments
            if seg.usable_for_highlight and not (seg.end < cand.start or seg.start > cand.end)
        ).strip()

        hook_type = cand.hook_type or "suspense"
        title = cand.title_text or cand.narrative_title or get_title_template(hook_type, idx)
        desc = f"{drama_name}精彩片段" if drama_name else (text[:50] if text else "精彩片段")
        phrase = get_hook_phrase(hook_type, idx)

        results.append({
            "title_text": title,
            "desc_text": desc,
            "hook_phrase": phrase,
        })
    return results

"""
时间轴处理工具类 - 参考 demoProject/highlight_timeline.py

注意：Duration_min / Duration_max 在输入参数中约定为"分钟"。
历史上 DEFAULT_DURATION_MIN/MAX 曾以"秒"为单位（90s / 720s），
与输入单位不一致，容易在维护时产生误解。这里将默认值统一声明为"分钟"。
"""

from typing import Any, Dict, List, Tuple

DEFAULT_DURATION_MIN_MINUTES = 1.5
DEFAULT_DURATION_MAX_MINUTES = 12.0
EPSILON = 1e-6


class TimelineProcessor:
    """时间轴处理器"""

    @staticmethod
    def _is_segment_existing(existing_segments: List[Tuple[float, float]], start: float, end: float) -> bool:
        """检查片段是否已存在于已有时间轴中"""
        for existing_start, existing_end in existing_segments:
            overlap_start = max(start, existing_start)
            overlap_end = min(end, existing_end)
            overlap_duration = overlap_end - overlap_start
            if overlap_duration > 0:
                overlap_ratio = overlap_duration / (end - start)
                if overlap_ratio >= 0.8:
                    return True
        return False

    @staticmethod
    def recalculate_timeline(params: Dict[str, Any]) -> Dict[str, Any]:
        """重新计算时间轴"""
        try:
            # 兼容 start_time / start_Time 两种命名（Coze 脚本使用 start_time）
            start_time: List[float] = (
                params.get('start_Time')
                or params.get('start_time')
                or []
            )
            end_time: List[float] = (
                params.get('end_Time')
                or params.get('end_time')
                or []
            )
            video_time_change: List[float] = params.get('video_time_change', [])
            weight_raw: List[float] = params.get('weight', [])
            dram_name = params.get('drama_name', '')
            
            existing_start_time: List[float] = params.get('existing_start_time', [])
            existing_end_time: List[float] = params.get('existing_end_time', [])

            try:
                output_number = int(params.get('Output_number', 0))
            except (ValueError, TypeError):
                output_number = 0

            try:
                duration_min_input = float(
                    params.get('Duration_min', DEFAULT_DURATION_MIN_MINUTES)
                )
                duration_max_input = float(
                    params.get('Duration_max', DEFAULT_DURATION_MAX_MINUTES)
                )

                duration_min_sec = duration_min_input * 60
                duration_max_sec = duration_max_input * 60

                if duration_min_sec <= 0:
                    duration_min_sec = DEFAULT_DURATION_MIN_MINUTES * 60
                if duration_max_sec <= 0:
                    duration_max_sec = DEFAULT_DURATION_MAX_MINUTES * 60
                if duration_min_sec >= duration_max_sec:
                    duration_min_sec = DEFAULT_DURATION_MIN_MINUTES * 60
                    duration_max_sec = DEFAULT_DURATION_MAX_MINUTES * 60
            except (ValueError, TypeError):
                duration_min_sec = DEFAULT_DURATION_MIN_MINUTES * 60
                duration_max_sec = DEFAULT_DURATION_MAX_MINUTES * 60

            if not start_time or not end_time:
                return {"error": "start_time 和 end_time 参数不能为空"}
            if len(start_time) != len(end_time):
                return {"error": "start_time 和 end_time 长度必须一致"}
            if not video_time_change:
                return {"error": "video_time_change 参数不能为空"}

            negative_indices = [i for i in range(len(start_time)) if start_time[i] > end_time[i]]
            if negative_indices:
                return {"error": f"存在 start_time > end_time 的片段"}

            weight = weight_raw[: len(start_time)]
            if len(weight) < len(start_time):
                weight += [0.2] * (len(start_time) - len(weight))

            sorted_vtc = sorted(list(set(video_time_change)))

            video_indices: List[int] = []
            current_video_idx = 0
            for t in start_time:
                while (current_video_idx + 1 < len(sorted_vtc) and
                       t >= sorted_vtc[current_video_idx + 1] - EPSILON):
                    current_video_idx += 1
                video_indices.append(current_video_idx)

            candidates: Dict[int, List[Tuple[float, float, bool]]] = {}

            existing_segments = list(zip(existing_start_time, existing_end_time))

            for i in range(len(start_time)):
                start = start_time[i]
                original_end = end_time[i]
                original_duration = original_end - start
                w = weight[i]
                vidx = video_indices[i]

                candidates[i] = []

                if w >= 0.9:
                    end_idx = min(vidx + 12, len(sorted_vtc))
                elif w >= 0.7:
                    end_idx = min(vidx + 5, len(sorted_vtc))
                elif w >= 0.4:
                    end_idx = min(vidx + 2, len(sorted_vtc))
                else:
                    end_idx = vidx + 1

                if duration_min_sec < original_duration <= duration_max_sec:
                    if not TimelineProcessor._is_segment_existing(existing_segments, start, original_end):
                        candidates[i].append((start, original_end, True))

                for j in range(vidx, end_idx):
                    cand_end = sorted_vtc[j]
                    if cand_end <= start + EPSILON:
                        continue
                    if abs(cand_end - original_end) < EPSILON:
                        continue

                    new_dur = cand_end - start
                    if duration_min_sec < new_dur <= duration_max_sec:
                        if not TimelineProcessor._is_segment_existing(existing_segments, start, cand_end):
                            candidates[i].append((start, cand_end, False))

            final_results: List[Tuple[float, float, int]] = []
            used_quota = 0

            sorted_indices_by_weight = sorted(range(len(start_time)), key=lambda x: -weight[x])

            core_results: List[Tuple[float, float, int]] = []
            for i in sorted_indices_by_weight:
                core_cand = next((c for c in candidates[i] if c[2]), None)
                if core_cand:
                    core_results.append((core_cand[0], core_cand[1], i))

            min_output = len(core_results)
            target_output = max(output_number, min_output) if output_number > 0 else min_output

            final_results.extend(core_results)
            used_quota = len(final_results)

            if used_quota < target_output:
                for i in sorted_indices_by_weight:
                    if used_quota >= target_output:
                        break
                    for cand in candidates[i]:
                        if not cand[2]:
                            if used_quota >= target_output:
                                break
                            if not any(abs(r[0]-cand[0]) < EPSILON and abs(r[1]-cand[1]) < EPSILON for r in final_results):
                                final_results.append((cand[0], cand[1], i))
                                used_quota += 1

            if output_number > 0 and output_number < min_output:
                final_results = core_results[:output_number]

            final_start = [r[0] for r in final_results]
            final_end = [r[1] for r in final_results]

            max_possible_count = sum(len(cands) for cands in candidates.values())
            used_duration_min_sec_rounded = round(duration_min_sec, 3)
            used_duration_max_sec_rounded = round(duration_max_sec, 3)

            result = {
                "success": True,
                "final_start_time": [round(s, 3) for s in final_start],
                "final_end_time": [round(e, 3) for e in final_end],
                "dram_name": dram_name,
                "count": len(final_start),
                "min_possible_count": min_output,
                "max_possible_count": max_possible_count,
                "used_duration_min_sec": used_duration_min_sec_rounded,
                "used_duration_max_sec": used_duration_max_sec_rounded,
                "params": params,
                "excluded_existing_count": len(existing_segments),
            }

            if not final_results and max_possible_count == 0:
                result["error"] = (
                    f"所有候选片段均未满足 Duration_min={used_duration_min_sec_rounded}s / "
                    f"Duration_max={used_duration_max_sec_rounded}s 约束"
                )

            return result

        except Exception as e:
            return {"success": False, "error": str(e)}
"""
钩子话术模板库。
为短剧切片提供不同类型的钩子话术，支持确定性选择和自定义模板。
"""
from __future__ import annotations

# 钩子话术模板：按钩子类型分组
HOOK_PHRASE_TEMPLATES: dict[str, list[str]] = {
    "suspense": [
        "结局万万没想到…",
        "真相竟然是…",
        "看到最后惊呆了…",
        "下一秒发生的事…",
        "你绝对猜不到结局！",
        "秘密即将揭晓…",
    ],
    "conflict": [
        "这一集彻底炸了！",
        "吵到天翻地覆！",
        "正面刚！谁也不让谁！",
        "矛盾全面爆发！",
        "这段吵得太真实了…",
    ],
    "twist": [
        "所有人都猜错了！",
        "剧情大反转！",
        "万万没想到的结局！",
        "反转再反转！",
        "看到最后我傻了…",
    ],
    "emotion": [
        "看哭了…",
        "太心疼了…",
        "泪目…",
        "这段太扎心了…",
        "谁懂这种心酸…",
    ],
    "action": [
        "全程高能！",
        "太刺激了！",
        "燃爆了！",
        "这段太炸了！",
        "肾上腺素飙升！",
    ],
}

# 标题文案模板
TITLE_TEMPLATES: dict[str, list[str]] = {
    "suspense": [
        "秘密即将揭开",
        "真相浮出水面",
        "惊人秘密曝光",
    ],
    "conflict": [
        "矛盾彻底爆发",
        "正面硬刚",
        "大战一触即发",
    ],
    "twist": [
        "剧情大反转",
        "结局出人意料",
        "谁也没想到",
    ],
    "emotion": [
        "泪目瞬间",
        "心碎时刻",
        "最扎心的一幕",
    ],
    "action": [
        "燃爆瞬间",
        "全程高能",
        "超燃画面",
    ],
}


def get_hook_phrase(hook_type: str, episode_number: int = 0) -> str:
    """
    从模板库中确定性选择一个钩子话术。
    基于 hook_type 和 episode_number 确保同一集不同片段选择不同话术。
    """
    templates = HOOK_PHRASE_TEMPLATES.get(hook_type, HOOK_PHRASE_TEMPLATES["suspense"])
    idx = episode_number % len(templates)
    phrase = templates[idx]
    # 替换 {ep} 占位符
    if episode_number > 0:
        phrase = phrase.replace("{ep}", str(episode_number))
    return phrase


def get_title_template(hook_type: str, variant: int = 0) -> str:
    """
    从模板库中确定性选择一个标题模板。
    variant 用于确保同一类型不同变体选择不同模板。
    """
    templates = TITLE_TEMPLATES.get(hook_type, TITLE_TEMPLATES["suspense"])
    idx = variant % len(templates)
    return templates[idx]

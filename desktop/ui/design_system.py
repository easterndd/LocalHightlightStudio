"""
设计规范 - UI 标准化常量

企业级项目设计规范，统一管理所有 UI 尺寸、间距、字体大小等。
所有前端组件应引用此文件中的常量。
"""

# ============================================================
# 布局间距 (Spacing)
# ============================================================

class Spacing:
    """间距规范"""
    NONE = 0
    XS = 4
    SM = 6
    MD = 8
    LG = 10
    XL = 16
    XXL = 24
    XXXL = 32
    
    # 卡片内部间距
    CARD_PADDING = (10, 8, 10, 8)
    CARD_SPACING = 5
    
    # 表单控件间距
    FORM_ROW_SPACING = 4
    FORM_LABEL_WIDTH = 58
    FORM_INPUT_HEIGHT = 24
    
    # 网格布局间距
    GRID_HORIZONTAL_SPACING = 6
    GRID_VERTICAL_SPACING = 5
    
    # 按钮间距
    BUTTON_SPACING = 8
    
    # 页面边距
    PAGE_MARGIN = (8, 6, 8, 6)


# ============================================================
# 字体大小 (Font Sizes)
# ============================================================

class FontSize:
    """字体大小规范 (pt)"""
    XXS = 7
    XS = 8
    SM = 8
    BASE = 9
    MD = 10
    LG = 11
    XL = 12
    XXL = 13
    XXXL = 15
    
    # 标题大小
    PAGE_TITLE = 12
    SECTION_TITLE = 10
    CARD_TITLE = 10
    BUTTON_TEXT = 9
    
    # 正文大小
    BODY = 9
    BODY_SM = 8
    HINT_TEXT = 8
    
    # 数字输入框
    INPUT_TEXT = 9


# ============================================================
# 控件尺寸 (Control Sizes)
# ============================================================

class ControlSize:
    """控件尺寸规范"""
    # 按钮高度
    BUTTON_SMALL = 18
    BUTTON_DEFAULT = 24
    BUTTON_LARGE = 32
    BUTTON_EXTRA_LARGE = 34
    
    # 按钮宽度
    BUTTON_MIN_WIDTH = 60
    BUTTON_DEFAULT_WIDTH = 128
    BUTTON_LARGE_WIDTH = 132
    BUTTON_PRIMARY_WIDTH = 172
    
    # 输入框高度
    INPUT_DEFAULT = 24
    INPUT_LARGE = 28
    
    # 输入框宽度
    INPUT_SHORT = 60
    INPUT_WIDTH_DEFAULT = 100
    INPUT_LONG = 150
    
    # SpinBox 宽度
    SPINBOX_SHORT = 62
    SPINBOX_DEFAULT = 88
    SPINBOX_LONG = 96
    
    # 卡片预览图
    WATERMARK_PREVIEW = (88, 64)
    
    # 进度面板
    PROGRESS_MIN_HEIGHT = 76
    
    # 日志面板
    LOG_MIN_HEIGHT = 132


# ============================================================
# 圆角 (Border Radius)
# ============================================================

class Radius:
    """圆角规范 (px)"""
    NONE = 0
    SM = 4
    DEFAULT = 6
    MD = 8
    LG = 10
    XL = 12
    FULL = 9999
    
    BUTTON = 6
    INPUT = 6
    CARD = 8
    PANEL = 8


# ============================================================
# 颜色 (Colors)
# ============================================================

class Color:
    """颜色规范"""
    # 主色
    PRIMARY = "#2563eb"
    PRIMARY_HOVER = "#1d4ed8"
    PRIMARY_PRESSED = "#1e40af"
    PRIMARY_SOFT = "#eff6ff"
    PRIMARY_TINT = "#dbeafe"
    
    # 成功
    SUCCESS = "#059669"
    SUCCESS_HOVER = "#047857"
    
    # 警告
    WARNING = "#d97706"
    WARNING_HOVER = "#b45309"
    
    # 错误
    ERROR = "#dc2626"
    ERROR_HOVER = "#b91c1c"
    
    # 文字
    TEXT_PRIMARY = "#111827"
    TEXT_SECONDARY = "#5f6f86"
    TEXT_PLACEHOLDER = "#94a3b8"
    
    # 背景
    BG_PAGE = "#f4efe6"
    BG_CARD = "#fffdf8"
    BG_INPUT = "#f8f3ea"
    
    # 边框
    BORDER = "#d8cdbd"
    BORDER_HOVER = "#2563eb"
    BORDER_FOCUS = "#2563eb"
    
    # 分割线
    DIVIDER = "#eadfce"
    
    # 禁用
    DISABLED_TEXT = "#8a96a8"
    DISABLED_BG = "#eee8de"


# ============================================================
# 字体族 (Font Families)
# ============================================================

class FontFamily:
    """字体族规范"""
    PRIMARY = "'Microsoft YaHei', 'PingFang SC', 'Segoe UI', sans-serif"
    MONOSPACE = "'Cascadia Code', 'Consolas', 'Microsoft YaHei', monospace"


# ============================================================
# 图标 (Icons)
# ============================================================

class Icon:
    """图标规范"""
    PLAY = "▶"
    STOP = "■"
    PAUSE = "⏸"
    CHECK = "✓"
    PLUS = "+"
    MINUS = "-"
    ARROW_RIGHT = "→"
    ARROW_DOWN = "▼"
    SETTINGS = "⚙"
    HELP = "?"
    REFRESH = "↻"


# ============================================================
# 组件类型 (Component Types)
# ============================================================

class ComponentType:
    """组件类型枚举"""
    BUTTON_PRIMARY = "primary"
    BUTTON_SECONDARY = "secondary"
    BUTTON_GHOST = "ghost"
    BUTTON_DANGER = "danger"
    
    INPUT_TEXT = "text"
    INPUT_PASSWORD = "password"
    INPUT_PATH = "path"
    
    SPINBOX_NUMBER = "number"


# ============================================================
# 快捷函数 (Helper Functions)
# ============================================================

def get_font(size: int = FontSize.BASE, weight: int = 400) -> str:
    """生成字体样式字符串"""
    from PyQt6.QtGui import QFont
    font = QFont(FontFamily.PRIMARY, size)
    font.setWeight(weight)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.ForceOutline)
    return font


def get_spacing(spacing_type: str) -> int:
    """根据类型获取间距值"""
    spacing_map = {
        'none': Spacing.NONE,
        'xs': Spacing.XS,
        'sm': Spacing.SM,
        'md': Spacing.MD,
        'lg': Spacing.LG,
        'xl': Spacing.XL,
    }
    return spacing_map.get(spacing_type, Spacing.MD)


# ============================================================
# 导出所有规范
# ============================================================

__all__ = [
    'Spacing',
    'FontSize',
    'ControlSize',
    'Radius',
    'Color',
    'FontFamily',
    'Icon',
    'ComponentType',
    'get_font',
    'get_spacing',
]

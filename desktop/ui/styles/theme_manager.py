"""
主题管理器 - 支持多套主题系统
根据主题颜色.txt文件实现
"""

from ui.design_system import Spacing, FontSize, ControlSize, Radius, Color


def apply_light_platform_theme(app) -> None:
    """Keep Qt widgets readable when Windows is using a dark system theme.

    Qt's native style can inherit the OS palette before the application's QSS
    is applied.  That is especially visible in QMessageBox, whose internal
    widgets are created by Qt.  The desktop product intentionally uses a
    light theme, so make the platform palette deterministic at startup.
    """
    from PyQt6.QtGui import QColor, QPalette
    from PyQt6.QtWidgets import QStyleFactory

    fusion = QStyleFactory.create("Fusion")
    if fusion is not None:
        app.setStyle(fusion)

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(Color.BG_PAGE))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(Color.TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.Base, QColor(Color.BG_INPUT))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(Color.BG_CARD))
    palette.setColor(QPalette.ColorRole.Text, QColor(Color.TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.Button, QColor(Color.BG_CARD))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(Color.TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(Color.BG_CARD))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(Color.TEXT_PRIMARY))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(Color.PRIMARY))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor(Color.PRIMARY))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(Color.TEXT_PLACEHOLDER))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor(Color.DISABLED_TEXT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor(Color.DISABLED_TEXT))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor(Color.DISABLED_TEXT))
    app.setPalette(palette)


class ThemeManager:
    """主题管理类"""

    # 主题常量
    DARK = "dark"
    LIGHT = "light"
    
    # 深空蓝紫系主题
    DARK_SAPPHIRE = "dark_sapphire"
    LIGHT_SAPPHIRE = "light_sapphire"
    
    # 深海青蓝系主题
    DARK_OCEAN = "dark_ocean"
    LIGHT_OCEAN = "light_ocean"

    # 主题颜色配置 - 深空蓝紫系
    SAPPHIRE_COLORS = {
        'dark': {
            'primary': '#5865F2',
            'primary_hover': '#4752C4',
            'primary_pressed': '#3C45A8',
            'secondary': '#A855F7',
            'bg': '#0F111A',
            'card': '#161A28',
            'input': '#1E2433',
            'border': '#2D3748',
            'text_primary': '#E2E8F0',
            'text_secondary': '#94A3B8',
            'success': '#10B981',
            'warning': '#F59E0B',
            'error': '#EF4444',
            'info': '#3B82F6'
        },
        'light': {
            'primary': '#4F46E5',
            'primary_hover': '#4338CA',
            'primary_pressed': '#3730A3',
            'secondary': '#9333EA',
            'bg': '#F4EFE6',
            'card': '#FFFDF8',
            'input': '#F8F3EA',
            'border': '#D8CDBD',
            'text_primary': '#1E293B',
            'text_secondary': '#70665A',
            'success': '#059669',
            'warning': '#D97706',
            'error': '#DC2626',
            'info': '#2563EB'
        }
    }

    # 主题颜色配置 - 深海青蓝系
    OCEAN_COLORS = {
        'dark': {
            'primary': '#06B6D4',
            'primary_hover': '#0891B2',
            'primary_pressed': '#0E7490',
            'secondary': '#8B5CF6',
            'bg': '#0B1120',
            'card': '#111827',
            'input': '#1F2937',
            'border': '#374151',
            'text_primary': '#F9FAFB',
            'text_secondary': '#9CA3AF',
            'success': '#10B981',
            'warning': '#F59E0B',
            'error': '#EF4444',
            'info': '#3B82F6'
        },
        'light': {
            'primary': '#0891B2',
            'primary_hover': '#0E7490',
            'primary_pressed': '#155E75',
            'secondary': '#7C3AED',
            'bg': '#F0F9FF',
            'card': '#FFFFFF',
            'input': '#E0F2FE',
            'border': '#BAE6FD',
            'text_primary': '#0C4A6E',
            'text_secondary': '#64748B',
            'success': '#059669',
            'warning': '#D97706',
            'error': '#DC2626',
            'info': '#2563EB'
        }
    }

    @staticmethod
    def get_theme_colors(theme=DARK_SAPPHIRE):
        """获取指定主题的颜色配置"""
        if theme in [ThemeManager.DARK, ThemeManager.DARK_SAPPHIRE]:
            return ThemeManager.SAPPHIRE_COLORS['dark']
        elif theme == ThemeManager.LIGHT_SAPPHIRE:
            return ThemeManager.SAPPHIRE_COLORS['light']
        elif theme == ThemeManager.DARK_OCEAN:
            return ThemeManager.OCEAN_COLORS['dark']
        elif theme == ThemeManager.LIGHT_OCEAN:
            return ThemeManager.OCEAN_COLORS['light']
        else:
            return ThemeManager.SAPPHIRE_COLORS['light']

    @staticmethod
    def is_dark_theme(theme):
        """判断是否为深色主题"""
        return theme in [ThemeManager.DARK, ThemeManager.DARK_SAPPHIRE, ThemeManager.DARK_OCEAN]

    @staticmethod
    def get_progress_bar_theme(is_dark=True):
        """获取进度条主题颜色配置"""
        if is_dark:
            return {
                'bg_color': (30, 41, 59),
                'gradient_colors': [
                    (88, 101, 242),
                    (110, 119, 229),
                    (168, 85, 247)
                ],
                'glow_colors': [
                    (88, 101, 242, 50),
                    (110, 119, 229, 30),
                    (168, 85, 247, 0)
                ],
                'text_color': (226, 232, 240)
            }
        else:
            return {
                'bg_color': (238, 226, 207),
                'border_color': (216, 197, 170),
                'gradient_colors': [
                    (255, 103, 112),
                    (255, 190, 70),
                    (30, 203, 174),
                    (59, 130, 246)
                ],
                'glow_colors': [
                    (255, 103, 112, 74),
                    (255, 190, 70, 52),
                    (30, 203, 174, 34),
                    (59, 130, 246, 0)
                ],
                'text_color': (17, 24, 39)
            }

    @staticmethod
    def get_style(theme=DARK_SAPPHIRE):
        """动态生成指定主题的样式"""
        colors = ThemeManager.get_theme_colors(theme)
        is_dark = ThemeManager.is_dark_theme(theme)
        log_bg = '#08081a' if is_dark else '#ffffff'
        log_border = '#1e1e44' if is_dark else colors['border']
        log_text = '#c0bff0' if is_dark else '#334155'
        progress_card = colors['card'] if not is_dark else colors['card']
        progress_hint_bg = 'rgba(88, 101, 242, 0.12)' if is_dark else 'rgba(79, 70, 229, 0.07)'
        progress_hint_border = 'rgba(88, 101, 242, 0.28)' if is_dark else 'rgba(79, 70, 229, 0.16)'
        group_title_bg = colors['card'] if is_dark else colors['bg']
        combo_drop_bg = colors['input'] if is_dark else '#F8FAFC'
        combo_arrow_color = colors['text_secondary'] if is_dark else '#475569'
        menu_selected_bg = 'rgba(88, 101, 242, 0.25)' if is_dark else 'rgba(79, 70, 229, 0.10)'
        menu_item_selected_bg = 'rgba(88, 101, 242, 0.30)' if is_dark else 'rgba(79, 70, 229, 0.12)'
        menu_selected_text = colors['text_primary'] if is_dark else colors['primary']
        msgbox_bg = colors['card'] if is_dark else '#FFFFFF'
        msgbox_text = colors['text_primary'] if is_dark else '#1E293B'
        
        return f"""
/* ============================================================
   动态生成主题样式
   主题: {theme}
   ============================================================ */

/* ===== 全局基础 ===== */
QMainWindow {{
    background-color: {colors['bg']};
}}

QWidget {{
    color: {colors['text_primary']};
    font-family: 'Microsoft YaHei', 'PingFang SC', 'SimHei', 'Segoe UI', sans-serif;
    font-size: 10pt;
}}

/* ===== 菜单栏 ===== */
QMenuBar {{
    background-color: {colors['card']};
    color: {colors['text_secondary']};
    padding: 2px 0;
    border-bottom: 1px solid {colors['border']};
}}

QMenuBar::item {{
    padding: 8px 16px;
    border-radius: 6px;
    margin: 2px 4px;
}}

QMenuBar::item:selected {{
    background-color: {menu_selected_bg};
    color: {menu_selected_text};
}}

QMenu {{
    background-color: {colors['card']};
    color: {colors['text_primary']};
    border: 1px solid {colors['border']};
    border-radius: 10px;
    padding: 6px;
}}

QMenu::item {{
    color: {colors['text_primary']};
    padding: 8px 28px;
    margin: 2px 6px;
    border-radius: 6px;
    min-width: 140px;
}}

QMenu::item:selected {{
    background-color: {menu_item_selected_bg};
    color: {menu_selected_text};
}}

QMenu::separator {{
    height: 1px;
    background-color: {colors['border']};
    margin: 4px 12px;
}}

/* ===== 通用按钮 ===== */
QPushButton {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary']}, stop:1 {colors['primary_pressed']});
    color: {'#ffffff' if is_dark else '#ffffff'};
    border: 1px solid rgba(88, 101, 242, 0.4);
    border-radius: 10px;
    padding: 10px 20px;
    font-size: 11pt;
    font-weight: 500;
    min-width: 100px;
    font-family: 'Microsoft YaHei', sans-serif;
}}

QPushButton:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary_hover']}, stop:1 {colors['primary']});
    border-color: rgba(88, 101, 242, 0.6);
}}

QPushButton:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary_pressed']}, stop:1 {colors['primary_pressed']});
    border-color: rgba(88, 101, 242, 0.8);
    padding: 11px 23px 9px 25px;
}}

QPushButton:disabled {{
    background-color: {colors['input']};
    color: {colors['text_secondary']};
    border: 1px solid {colors['border']};
}}

/* ===== 主操作按钮 ===== */
QPushButton#startBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['success']}, stop:1 {colors['success']});
    border: 1px solid rgba(16, 185, 129, 0.4);
    font-size: 12pt;
    font-weight: 600;
    min-width: 170px;
    padding: 10px 24px;
}}

QPushButton#startBtn:hover {{
    background: {colors['success']};
    border-color: rgba(16, 185, 129, 0.6);
}}

QPushButton#stopBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['error']}, stop:1 {colors['error']});
    border: 1px solid rgba(239, 68, 68, 0.4);
    font-size: 12pt;
    font-weight: 600;
    min-width: 140px;
    padding: 10px 24px;
}}

QPushButton#stopBtn:hover {{
    background: {colors['error']};
    border-color: rgba(239, 68, 68, 0.6);
}}

QPushButton#openOutputBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['input']}, stop:1 {colors['border']});
    border: 1px solid {colors['border']};
    font-size: 12pt;
    font-weight: 500;
    min-width: 150px;
    padding: 10px 24px;
}}

QPushButton#selectBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['input']}, stop:1 {colors['border']});
    border: 1px solid {colors['border']};
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 9pt;
    min-width: 56px;
    max-width: 64px;
    font-weight: 500;
}}

QPushButton#selectBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary']}, stop:1 {colors['primary_pressed']});
}}

QPushButton#dramaRootBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary']}, stop:1 {colors['primary_pressed']});
    border: 1px solid rgba(88, 101, 242, 0.4);
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 10pt;
    min-width: 120px;
    font-weight: 600;
}}

QPushButton#refreshBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['input']}, stop:1 {colors['border']});
    border: 1px solid {colors['border']};
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    min-width: 70px;
    font-weight: 500;
}}

QPushButton#refreshBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary']}, stop:1 {colors['primary_pressed']});
}}

QPushButton#pageBtn {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['input']}, stop:1 {colors['border']});
    border: 1px solid {colors['border']};
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    min-width: 80px;
    font-weight: 500;
}}

QPushButton#pageBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {colors['primary']}, stop:1 {colors['primary_pressed']});
}}

QPushButton#pageBtn:disabled {{
    background-color: {colors['bg']};
    color: {colors['text_secondary']};
    border: 1px solid {colors['border']};
}}

/* ===== 标签 ===== */
QLabel {{
    color: {colors['text_primary']};
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
}}

QLabel#titleLabel {{
    font-size: 12pt;
    font-weight: 700;
    color: {colors['text_primary']};
}}

QLabel#subtitleLabel {{
    color: {colors['text_secondary']};
    font-size: 9pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
}}

QLabel#countLabel {{
    color: {colors['text_secondary']};
    font-size: 10pt;
}}

/* ===== Tab 标签页 ===== */
QTabWidget#rightTabWidget::pane {{
    border: 1px solid {colors['border']};
    border-radius: 10px;
    background-color: {colors['bg']};
    top: -1px;
}}

QTabWidget#rightTabWidget QTabBar::tab {{
    background-color: {colors['card']};
    color: {colors['text_secondary']};
    border: 1px solid {colors['border']};
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 10px 20px;
    margin-right: 2px;
    font-size: 10pt;
    font-weight: 500;
    min-width: 80px;
}}

QTabWidget#rightTabWidget QTabBar::tab:hover {{
    background-color: {colors['input']};
    color: {colors['text_primary']};
}}

QTabWidget#rightTabWidget QTabBar::tab:selected {{
    background-color: {colors['bg']};
    color: {colors['primary']};
    border-color: {colors['primary']};
    border-bottom: 2px solid {colors['bg']};
    font-weight: 600;
}}

/* ===== 统计面板卡片 ===== */
QFrame#statSectionFrame {{
    background-color: {colors['card']};
    border: 1px solid {colors['border']};
    border-radius: 12px;
}}

QLabel#sectionTitle {{
    font-size: 11pt;
    font-weight: 600;
    color: {colors['primary']};
}}

QFrame#statCard {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 10px;
}}

QLabel#statLabel {{
    font-size: 9pt;
    color: {colors['text_secondary']};
}}

QLabel#statValue {{
    font-size: 20pt;
    font-weight: 700;
}}

QLabel#statUnit {{
    font-size: 10pt;
    color: {colors['text_secondary']};
}}

QLabel#hintLabel {{
    font-size: 9pt;
    color: {colors['text_secondary']};
}}

/* ===== 任务历史面板 ===== */
QFrame#taskStatsFrame {{
    background-color: {colors['card']};
    border: 1px solid {colors['border']};
    border-radius: 10px;
}}

QFrame#taskCardFrame {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 8px;
}}

QLabel#taskTitleLabel {{
    font-size: 10pt;
    font-weight: 600;
    color: {colors['text_primary']};
}}

QLabel#taskInfoLabel {{
    font-size: 9pt;
    color: {colors['text_secondary']};
}}

/* ===== 输入框 ===== */
QLineEdit {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 8px;
    padding: 8px 12px;
    color: {colors['text_primary']};
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
}}

QLineEdit:hover {{
    border-color: {colors['text_secondary']};
}}

QLineEdit:focus {{
    border-color: {colors['primary']};
}}

QLineEdit:disabled {{
    background-color: {colors['bg']};
    color: {colors['text_secondary']};
}}

/* ===== 下拉框 ===== */
QComboBox {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 8px;
    padding: 6px 34px 6px 12px;
    color: {colors['text_primary']};
    font-size: 10pt;
    min-width: 120px;
}}

QComboBox:hover {{
    border-color: {colors['text_secondary']};
}}

QComboBox:focus {{
    border-color: {colors['primary']};
}}

QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 30px;
    border-left: 1px solid {colors['border']};
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
    background-color: {combo_drop_bg};
}}

QComboBox::down-arrow {{
    image: none;
    width: 0;
    height: 0;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid {combo_arrow_color};
    margin-right: 10px;
}}

QComboBox QAbstractItemView {{
    background-color: {colors['card']};
    border: 1px solid {colors['border']};
    border-radius: 8px;
    selection-background-color: rgba(88, 101, 242, 0.3);
    color: {colors['text_primary']};
    outline: none;
}}

/* ===== 列表 ===== */
QListWidget {{
    background-color: {colors['card']};
    border: 1px solid {colors['border']};
    border-radius: 10px;
    outline: none;
}}

QListWidget::item {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 8px;
    margin: 4px;
    padding: 8px;
}}

QListWidget::item:selected {{
    background-color: rgba(88, 101, 242, 0.2);
    border-color: {colors['primary']};
}}

/* ===== 滚动条 ===== */
QScrollBar:vertical {{
    background-color: {colors['card']};
    width: 8px;
    border-radius: 4px;
}}

QScrollBar:horizontal {{
    background-color: {colors['card']};
    height: 8px;
    border-radius: 4px;
}}

QScrollBar::handle:vertical {{
    background-color: {colors['border']};
    border-radius: 4px;
}}

QScrollBar::handle:horizontal {{
    background-color: {colors['border']};
    border-radius: 4px;
}}

QScrollBar::handle:vertical:hover {{
    background-color: {colors['text_secondary']};
}}

QScrollBar::handle:horizontal:hover {{
    background-color: {colors['text_secondary']};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    height: 0;
    width: 0;
}}

/* ===== 进度条 ===== */
QProgressBar {{
    background-color: {colors['input']};
    border: 1px solid {colors['border']};
    border-radius: 6px;
    text-align: center;
    color: {colors['text_primary']};
    font-size: 9pt;
}}

QProgressBar::chunk {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {colors['primary']}, stop:1 {colors['secondary']});
    border-radius: 4px;
}}

/* ===== 进度与日志区域 ===== */
QFrame#stepFrame {{
    background-color: {progress_card};
    border: 1px solid {colors['border']};
    border-radius: 14px;
}}

QFrame#infoFrame {{
    background-color: transparent;
    border: none;
    border-radius: 0;
}}

QLabel#progressMainLabel {{
    font-size: 13pt;
    font-weight: 700;
    color: {colors['text_primary']};
    padding: 10px 12px;
    background-color: {progress_hint_bg};
    border: 1px solid {progress_hint_border};
    border-radius: 10px;
}}

QLabel#detailLabel {{
    color: {colors['text_secondary']};
}}

QLabel#timeLabel {{
    color: {colors['text_secondary']};
}}

QTextEdit#logViewer {{
    background-color: {log_bg};
    border: 1px solid {log_border};
    border-radius: 3px;
    color: {log_text};
    font-family: 'Microsoft YaHei', 'PingFang SC', 'Consolas', 'Cascadia Code', 'Courier New', monospace;
    font-size: 9pt;
    padding: 8px;
    selection-background-color: rgba(88, 101, 242, 0.22);
    selection-color: {colors['text_primary']};
}}

/* ===== 分组框 ===== */
QGroupBox {{
    background-color: transparent;
    border: none;
    border-radius: 0;
    margin-top: 0;
    padding-top: 0;
}}

QGroupBox::title {{
    color: {colors['primary']};
    font-size: 9pt;
    font-weight: 600;
    padding: 0;
    left: 0;
    top: 0;
    background-color: transparent;
    border: none;
}}

/* ===== 工具按钮 ===== */
QToolButton {{
    background-color: transparent;
    color: {colors['text_secondary']};
    border: none;
    border-radius: 6px;
    padding: 6px;
}}

QLineEdit#pathLineEdit {{
    padding: 2px 10px;
    min-height: 24px;
    line-height: 18px;
}}

QToolButton:hover {{
    background-color: {colors['input']};
    color: {colors['text_primary']};
}}

QToolButton:checked {{
    background-color: rgba(88, 101, 242, 0.2);
    color: {colors['primary']};
}}

/* ===== 专业剪辑软件布局外壳 ===== */
QWidget#appRoot {{
    background-color: {'#08111c' if is_dark else colors['bg']};
}}

QFrame#appHeader {{
    background: {'#0b1624' if is_dark else '#ffffff'};
    border: none;
    border-radius: 0;
}}

QLabel#appLogo {{
    background: transparent;
    border: 1.5px solid {'#60a5fa' if is_dark else colors['primary']};
    border-radius: 7px;
}}

QLabel#appTitle {{
    color: {'#f4f8ff' if is_dark else colors['text_primary']};
    font-size: 11pt;
    font-weight: 700;
}}

QLabel#appSubtitle,
QLabel#headerStatus {{
    color: {'#7f91a8' if is_dark else colors['text_secondary']};
    font-size: 8.5pt;
}}

QFrame#sideNav {{
    background: {'#0b1420' if is_dark else '#ffffff'};
    border: 1px solid {'#152536' if is_dark else colors['border']};
    border-radius: 8px;
}}

QPushButton#sideNavButton {{
    background-color: transparent;
    color: {'#a8b3c2' if is_dark else colors['text_secondary']};
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 8px 10px;
    text-align: left;
    font-size: 10pt;
    font-weight: 500;
    min-width: 0;
}}

QPushButton#sideNavButton:hover {{
    background-color: {'#111f2f' if is_dark else colors['input']};
    color: {'#f4f8ff' if is_dark else colors['text_primary']};
    border-color: {'#20364e' if is_dark else colors['border']};
}}

QPushButton#sideNavButton[active="true"] {{
    background-color: {'#12253a' if is_dark else 'rgba(79, 70, 229, 0.09)'};
    color: {'#63a4ff' if is_dark else colors['primary']};
    border-color: {'#24527a' if is_dark else colors['primary']};
    font-weight: 700;
}}

QFrame#workspaceFrame {{
    background-color: transparent;
    border: none;
}}

QSplitter#contentSplitter::handle {{
    background-color: {'#0f1b2a' if is_dark else '#e2e8f0'};
    width: 4px;
    height: 4px;
    border-radius: 2px;
}}

QSplitter#contentSplitter::handle:hover {{
    background-color: {'#2f80ff' if is_dark else colors['primary']};
}}

QWidget#dramaPanel,
QWidget#progressPanel {{
    background: {'#0d1826' if is_dark else '#ffffff'};
    border: 1px solid {'#192b3d' if is_dark else colors['border']};
    border-radius: 6px;
}}

QFrame#sectionFrame {{
    background: {'#0a1522' if is_dark else '#ffffff'};
    border: none;
    border-top: 1px solid {'#152638' if is_dark else '#e2e8f0'};
    border-radius: 0;
}}

QFrame#sectionFrame[panelRole="stats"] {{
    background: transparent;
    border: none;
    border-radius: 0;
}}

QWidget#dramaPanel {{
    padding: 4px;
}}

QLabel#panelTitle {{
    color: {'#f4f8ff' if is_dark else colors['text_primary']};
    font-size: 10pt;
    font-weight: 700;
}}

QTabWidget#rightTabWidget::pane {{
    border: 1px solid {'#192b3d' if is_dark else colors['border']};
    border-radius: 8px;
    background-color: {'#0d1826' if is_dark else '#ffffff'};
    top: -1px;
}}

QTabWidget#rightTabWidget QTabBar::tab {{
    background-color: {'#0b1420' if is_dark else '#f8fafc'};
    color: {'#8ea1b7' if is_dark else colors['text_secondary']};
    border: 1px solid {'#18283a' if is_dark else colors['border']};
    border-bottom: none;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    padding: 9px 18px;
    margin-right: 4px;
    min-width: 88px;
    font-size: 9.5pt;
    font-weight: 600;
}}

QTabWidget#rightTabWidget QTabBar::tab:selected {{
    background-color: {'#0d1826' if is_dark else '#ffffff'};
    color: {'#63a4ff' if is_dark else colors['primary']};
    border-color: {'#2f80ff' if is_dark else colors['primary']};
}}

QTabWidget#rightTabWidget QTabBar::tab:hover {{
    background-color: {'#132235' if is_dark else colors['input']};
    color: {'#f4f8ff' if is_dark else colors['text_primary']};
}}

QFrame#statSectionFrame {{
    background: transparent;
    border: none;
    border-radius: 0;
}}

QFrame#taskStatsFrame {{
    background-color: {'#101d2b' if is_dark else '#ffffff'};
    border: 1px solid {'rgba(99, 164, 255, 0.12)' if is_dark else 'rgba(148, 163, 184, 0.28)'};
    border-radius: 6px;
}}

QFrame#taskCardFrame {{
    background-color: {'rgba(18, 34, 53, 0.72)' if is_dark else colors['input']};
    border: 1px solid {'rgba(99, 164, 255, 0.16)' if is_dark else 'rgba(148, 163, 184, 0.24)'};
    border-radius: 5px;
}}

QFrame#statCard {{
    border-radius: 6px;
}}

QFrame#statCard[statRole="info"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {'rgba(31, 78, 128, 0.42)' if is_dark else 'rgba(219, 234, 254, 0.85)'},
        stop:1 {'rgba(25, 48, 82, 0.55)' if is_dark else 'rgba(239, 246, 255, 0.95)'});
    border: 1px solid {'rgba(96, 165, 250, 0.20)' if is_dark else 'rgba(96, 165, 250, 0.26)'};
}}

QFrame#statCard[statRole="success"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {'rgba(18, 90, 73, 0.42)' if is_dark else 'rgba(209, 250, 229, 0.85)'},
        stop:1 {'rgba(20, 60, 58, 0.54)' if is_dark else 'rgba(236, 253, 245, 0.95)'});
    border: 1px solid {'rgba(52, 211, 153, 0.18)' if is_dark else 'rgba(16, 185, 129, 0.24)'};
}}

QFrame#statCard[statRole="danger"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {'rgba(105, 45, 56, 0.42)' if is_dark else 'rgba(254, 226, 226, 0.85)'},
        stop:1 {'rgba(62, 36, 51, 0.54)' if is_dark else 'rgba(254, 242, 242, 0.95)'});
    border: 1px solid {'rgba(248, 113, 113, 0.18)' if is_dark else 'rgba(239, 68, 68, 0.22)'};
}}

QFrame#statCard[statRole="accent"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 {'rgba(61, 55, 126, 0.42)' if is_dark else 'rgba(237, 233, 254, 0.85)'},
        stop:1 {'rgba(42, 47, 93, 0.55)' if is_dark else 'rgba(245, 243, 255, 0.95)'});
    border: 1px solid {'rgba(167, 139, 250, 0.20)' if is_dark else 'rgba(139, 92, 246, 0.24)'};
}}

QLabel#statLabel {{
    font-size: 8.5pt;
    color: {'#8da0b8' if is_dark else colors['text_secondary']};
}}

QLabel#statValue {{
    font-size: 17pt;
    font-weight: 800;
}}

QLabel#hintLabel {{
    font-size: 8.5pt;
    color: {'#6f8197' if is_dark else colors['text_secondary']};
}}

QListWidget {{
    background-color: {'#0b1420' if is_dark else '#ffffff'};
    border: 1px solid {'#1a2d41' if is_dark else colors['border']};
    border-radius: 6px;
    padding: 4px;
}}

QListWidget::item {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    margin: 1px;
    padding: 7px 10px;
}}

QListWidget::item:hover {{
    background-color: {'#122235' if is_dark else colors['input']};
    border-color: {'#223b55' if is_dark else colors['border']};
}}

QListWidget::item:selected {{
    background-color: {'#143456' if is_dark else 'rgba(79, 70, 229, 0.10)'};
    border-color: {'#2f80ff' if is_dark else colors['primary']};
    color: {'#f4f8ff' if is_dark else colors['text_primary']};
}}

QTextEdit#logViewer {{
    background-color: {'#08111c' if is_dark else '#ffffff'};
    border: 1px solid {'#17283a' if is_dark else colors['border']};
    border-radius: 5px;
    color: {'#bec9d7' if is_dark else '#334155'};
    font-family: 'Cascadia Code', 'Consolas', 'Microsoft YaHei', monospace;
    font-size: 9pt;
    padding: 6px;
}}

QFrame#transportBar {{
    background: {'#0b1420' if is_dark else '#ffffff'};
    border: 1px solid {'#152536' if is_dark else colors['border']};
    border-radius: 6px;
    padding: 0;
}}

QPushButton#startBtn {{
    background: {'#2f6fe8' if is_dark else colors['primary']};
    border: 1px solid {'#4b8cff' if is_dark else colors['primary_hover']};
    border-radius: 6px;
    color: #ffffff;
    font-size: 11pt;
    font-weight: 700;
    min-width: 180px;
}}

QPushButton#startBtn:hover {{
    background: {'#3f82ff' if is_dark else colors['primary_hover']};
}}

QPushButton#stopBtn {{
    background: {'#2a1822' if is_dark else '#fee2e2'};
    border: 1px solid {'#5b2435' if is_dark else '#fecaca'};
    border-radius: 6px;
    color: {'#ff8da0' if is_dark else '#b91c1c'};
    font-size: 11pt;
    font-weight: 700;
    min-width: 160px;
}}

QPushButton#stopBtn:disabled {{
    background: {'#111b27' if is_dark else colors['input']};
    border: 1px solid {'#1b2a3a' if is_dark else colors['border']};
    color: {'#536173' if is_dark else colors['text_secondary']};
}}

QPushButton#openOutputBtn {{
    background: {'#111d2b' if is_dark else colors['input']};
    border: 1px solid {'#23394f' if is_dark else colors['border']};
    border-radius: 6px;
    color: {'#dce6f2' if is_dark else colors['text_primary']};
    font-size: 11pt;
    font-weight: 600;
    min-width: 170px;
}}

QPushButton#openOutputBtn:hover {{
    background: {'#16283b' if is_dark else '#eef2ff'};
    border-color: {'#3a5875' if is_dark else colors['primary']};
}}

QPushButton#dramaRootBtn,
QPushButton#dramaSelectBtn,
QPushButton#refreshBtn,
QPushButton#pageBtn,
QPushButton#selectBtn {{
    background: {'#111d2b' if is_dark else '#f8fafc'};
    border: 1px solid {'#23394f' if is_dark else colors['border']};
    border-radius: 6px;
    color: {'#cdd8e5' if is_dark else colors['text_primary']};
    font-size: 9pt;
    font-weight: 600;
    min-width: 0;
    padding: 5px 10px;
}}

QLabel#progressMainLabel {{
    font-size: 10pt;
    padding: 6px 8px;
    border-radius: 6px;
}}

QFrame#stepFrame {{
    border-radius: 6px;
}}

QFrame#infoFrame {{
    background-color: transparent;
    border: none;
}}

QPushButton#dramaRootBtn:hover,
QPushButton#dramaSelectBtn:hover,
QPushButton#refreshBtn:hover,
QPushButton#pageBtn:hover,
QPushButton#selectBtn:hover {{
    background: {'#17304a' if is_dark else '#eef2ff'};
    border-color: {'#2f80ff' if is_dark else colors['primary']};
    color: {'#ffffff' if is_dark else colors['primary']};
}}

QPushButton#pageBtn:disabled {{
    background: {'#0e1723' if is_dark else colors['input']};
    border-color: {'#1a2939' if is_dark else colors['border']};
    color: {'#526173' if is_dark else colors['text_secondary']};
}}

/* ===== 消息框 ===== */
QMessageBox,
QMessageBox QWidget {{
    background-color: {msgbox_bg};
    color: {msgbox_text};
}}

QMessageBox QLabel,
QMessageBox QLabel#qt_msgbox_label,
QMessageBox QLabel#qt_msgbox_informativelabel {{
    color: {msgbox_text};
    background-color: transparent;
    font-size: 10pt;
}}

QMessageBox QPushButton {{
    min-width: 110px;
    padding: 9px 20px;
}}

/* ===== 状态栏 ===== */
QStatusBar {{
    background-color: {'#08111c' if is_dark else colors['card']};
    color: {'#708198' if is_dark else colors['text_secondary']};
    border-top: 1px solid {'#152536' if is_dark else colors['border']};
    font-size: 9pt;
}}
"""
    @staticmethod
    def get_dark_style():
        """Midnight Sapphire 暗色主题"""
        return """
/* ============================================================
   Midnight Sapphire — 深邃夜空蓝紫基调
   背景 #0a0a14 → 表面 #13132b → 输入 #1a1a3e → 悬停 #222255
   主色 #7c5cfc  成功 #34d399  警告 #fbbf24  危险 #f87171
   ============================================================ */

/* ===== 全局基础 ===== */
QMainWindow {
    background-color: #0a0a14;
}

QWidget {
    color: #e0dff0;
    font-family: 'Microsoft YaHei', 'PingFang SC', 'SimHei', 'Segoe UI', sans-serif;
    font-size: 10pt;
}

/* ===== 菜单栏 ===== */
QMenuBar {
    background-color: #0d0d22;
    color: #c8c8e0;
    padding: 2px 0;
    border-bottom: 1px solid #1e1e42;
}

QMenuBar::item {
    padding: 8px 16px;
    border-radius: 6px;
    margin: 2px 4px;
}

QMenuBar::item:selected {
    background-color: rgba(124, 92, 252, 0.25);
}

QMenu {
    background-color: #151530;
    border: 1px solid #2a2a55;
    border-radius: 10px;
    padding: 6px;
}

QMenu::item {
    padding: 8px 28px;
    margin: 2px 6px;
    border-radius: 6px;
    min-width: 140px;
}

QMenu::item:selected {
    background-color: rgba(124, 92, 252, 0.3);
}

QMenu::separator {
    height: 1px;
    background-color: #2a2a55;
    margin: 4px 12px;
}

/* ===== 通用按钮 ===== */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:1 #6548d8);
    color: #ffffff;
    border: 1px solid rgba(124, 92, 252, 0.4);
    border-radius: 10px;
    padding: 10px 20px;
    font-size: 11pt;
    font-weight: 500;
    min-width: 100px;
    font-family: 'Microsoft YaHei', sans-serif;
}

QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #9075ff, stop:1 #7c5cfc);
    border-color: rgba(144, 117, 255, 0.6);
}

QPushButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #5a3de0, stop:1 #4a2dcc);
    border-color: rgba(90, 61, 224, 0.8);
    padding: 11px 23px 9px 25px;
}

QPushButton:disabled {
    background-color: #1e1e3a;
    color: #555580;
    border: 1px solid #2a2a44;
}

/* ===== 主操作按钮 ===== */
QPushButton#startBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #34d399, stop:1 #10b981);
    border: 1px solid rgba(52, 211, 153, 0.4);
    font-size: 12pt;
    font-weight: 600;
    min-width: 170px;
    padding: 10px 24px;
}

QPushButton#startBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #40e8a9, stop:1 #34d399);
    border-color: rgba(64, 232, 169, 0.6);
}

QPushButton#startBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #059669, stop:1 #047857);
}

QPushButton#stopBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #f87171, stop:1 #ef4444);
    border: 1px solid rgba(248, 113, 113, 0.4);
    font-size: 12pt;
    font-weight: 600;
    min-width: 140px;
    padding: 10px 24px;
}

QPushButton#stopBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #f98b8b, stop:1 #f87171);
    border-color: rgba(249, 139, 139, 0.6);
}

QPushButton#stopBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #dc2626, stop:1 #b91c1c);
}

QPushButton#stopBtn:disabled {
    background-color: #3a1e2e;
    color: #6e5060;
    border: 1px solid #4a2e3e;
}

QPushButton#openOutputBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #5a5a8a, stop:1 #4a4a7a);
    border: 1px solid rgba(90, 90, 138, 0.4);
    font-size: 12pt;
    font-weight: 500;
    min-width: 150px;
    padding: 10px 24px;
}

QPushButton#openOutputBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7a7aaa, stop:1 #6a6a9a);
    border-color: rgba(122, 122, 170, 0.6);
}

QPushButton#selectBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #55558a, stop:1 #45457a);
    border: 1px solid #3a3a66;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 9pt;
    min-width: 56px;
    max-width: 64px;
    font-weight: 500;
}

QPushButton#selectBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:1 #6548d8);
    border-color: rgba(124, 92, 252, 0.5);
}

QPushButton#dramaSelectBtn {
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 10pt;
    min-width: 100px;
    font-weight: 500;
}

QPushButton#dramaRootBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:1 #6548d8);
    border: 1px solid rgba(124, 92, 252, 0.4);
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 10pt;
    min-width: 120px;
    font-weight: 600;
}

QPushButton#dramaRootBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #9075ff, stop:1 #7c5cfc);
}

/* ===== 刷新/分页按钮 ===== */
QPushButton#refreshBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #3a3a6a, stop:1 #2e2e58);
    border: 1px solid #4a4a7a;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    min-width: 70px;
    font-weight: 500;
}

QPushButton#refreshBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:1 #6548d8);
    border-color: rgba(124, 92, 252, 0.5);
}

QPushButton#pageBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #3a3a6a, stop:1 #2e2e58);
    border: 1px solid #4a4a7a;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    min-width: 80px;
    font-weight: 500;
}

QPushButton#pageBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:1 #6548d8);
    border-color: rgba(124, 92, 252, 0.5);
}

QPushButton#pageBtn:disabled {
    background-color: #1a1a3a;
    color: #444466;
    border: 1px solid #2a2a44;
}

/* ===== 标签 ===== */
QLabel {
    color: #e0dff0;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
}

QLabel#titleLabel {
    font-size: 12pt;
    font-weight: 700;
    color: #c0bfe0;
}

QLabel#subtitleLabel {
    color: #7878b0;
    font-size: 9pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
}

QLabel#countLabel {
    color: #6666a0;
    font-size: 10pt;
}

/* ===== Tab 标签页 ===== */
QTabWidget#rightTabWidget::pane {
    border: 1px solid #222255;
    border-radius: 10px;
    background-color: #0e0e20;
    top: -1px;
}

QTabWidget#rightTabWidget::tab-bar {
    alignment: left;
}

QTabWidget#rightTabWidget QTabBar::tab {
    background-color: #13132b;
    color: #8888b0;
    border: 1px solid #222255;
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 10px 20px;
    margin-right: 2px;
    font-size: 10pt;
    font-weight: 500;
    min-width: 80px;
}

QTabWidget#rightTabWidget QTabBar::tab:hover {
    background-color: #1a1a3e;
    color: #c0bfe0;
}

QTabWidget#rightTabWidget QTabBar::tab:selected {
    background-color: #0e0e20;
    color: #a89cff;
    border-color: #7c5cfc;
    border-bottom: 2px solid #0e0e20;
    font-weight: 600;
}

/* ===== 统计面板卡片 ===== */
QFrame#statSectionFrame {
    background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 12px;
}

QLabel#sectionTitle {
    font-size: 11pt;
    font-weight: 600;
    color: #a89cff;
}

QFrame#statCard {
    background-color: #1a1a3e;
    border: 1px solid #2a2a55;
    border-radius: 10px;
}

QLabel#statLabel {
    font-size: 9pt;
    color: #8888b0;
}

QLabel#statValue {
    font-size: 20pt;
    font-weight: 700;
}

QLabel#statUnit {
    font-size: 10pt;
    color: #6666a0;
}

QLabel#hintLabel {
    font-size: 9pt;
    color: #555580;
}

/* ===== 任务历史面板 ===== */
QFrame#taskStatsFrame {
    background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 10px;
}

QLabel#taskStatLabel {
    font-size: 10pt;
    font-weight: 600;
    color: #a89cff;
}

QLabel#taskStatSuccess {
    font-size: 10pt;
    font-weight: 600;
    color: #34d399;
}

QLabel#taskStatFailed {
    font-size: 10pt;
    font-weight: 600;
    color: #f87171;
}

QLabel#taskStatRunning {
    font-size: 10pt;
    font-weight: 600;
    color: #60a5fa;
}

QLabel#pageLabel {
    font-size: 9pt;
    color: #8888b0;
}

/* ===== 表格 ===== */
QTableWidget {
    background-color: #0e0e20;
    alternate-background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 10px;
    gridline-color: #1e1e44;
    color: #d0cff0;
    font-size: 10pt;
    selection-background-color: rgba(124, 92, 252, 0.2);
    selection-color: #e0dff0;
    outline: none;
}

QTableWidget::item {
    padding: 8px 12px;
    border-bottom: 1px solid #1a1a3e;
}

QTableWidget::item:hover {
    background-color: #1a1a3e;
}

QTableWidget::item:selected {
    background-color: rgba(124, 92, 252, 0.15);
}

QHeaderView::section {
    background-color: #13132b;
    color: #a89cff;
    border: none;
    border-bottom: 2px solid #222255;
    border-right: 1px solid #1a1a3e;
    padding: 10px 12px;
    font-size: 10pt;
    font-weight: 600;
}

QHeaderView::section:hover {
    background-color: #1a1a3e;
    color: #c0bfe0;
}

/* ===== 列表 ===== */
QListWidget {
    background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 10px;
    padding: 4px;
    outline: none;
    color: #d0cff0;
    font-size: 10pt;
}

QListWidget::item {
    padding: 10px 14px;
    margin: 2px 4px;
    border-radius: 8px;
    border: 1px solid transparent;
}

QListWidget::item:hover {
    background-color: #1c1c44;
    border: 1px solid #2e2e60;
}

QListWidget::item:selected {
    background-color: rgba(124, 92, 252, 0.2);
    border: 1px solid rgba(124, 92, 252, 0.4);
    color: #c8b8ff;
}

/* ===== 复选框 ===== */
QCheckBox {
    color: #d0cff0;
    font-size: 10pt;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 22px;
    height: 22px;
    border-radius: 6px;
    background-color: #1a1a3e;
    border: 2px solid #3a3a66;
}

QCheckBox::indicator:hover {
    border-color: #7c5cfc;
}

QCheckBox::indicator:checked {
    background-color: #7c5cfc;
    border-color: #7c5cfc;
}

/* ===== 单行输入框 ===== */
QLineEdit {
    background-color: #1a1a3e;
    border: 2px solid #2a2a55;
    border-radius: 10px;
    padding: 2px 8px;
    color: #e8e6f8;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
    selection-background-color: rgba(124, 92, 252, 0.4);
    selection-color: #ffffff;
}

QLineEdit:hover {
    border-color: #3e3e72;
}

QLineEdit:focus {
    border-color: #7c5cfc;
    background-color: #1e1e46;
}

QLineEdit::placeholder {
    color: #5a5a88;
    font-size: 10pt;
    font-style: italic;
}

/* ===== 下拉框 ===== */
QComboBox {
    background-color: #1a1a3e;
    border: 2px solid #2a2a55;
    border-radius: 10px;
    padding: 9px 14px;
    color: #e8e6f8;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
    min-height: 20px;
}

QComboBox:hover {
    border-color: #3e3e72;
}

QComboBox:focus {
    border-color: #7c5cfc;
}

QComboBox::drop-down {
    border: none;
    border-radius: 0 10px 10px 0;
    background-color: #252550;
    width: 30px;
}

QComboBox QAbstractItemView {
    background-color: #151530;
    border: 1px solid #2a2a55;
    border-radius: 8px;
    padding: 4px;
    selection-background-color: rgba(124, 92, 252, 0.3);
    selection-color: #e8e6f8;
}

QComboBox QAbstractItemView::item {
    padding: 8px 14px;
    border-radius: 6px;
    margin: 1px 4px;
}

/* ===== 数字输入框 ===== */
QSpinBox, QDoubleSpinBox {
    background-color: #1a1a3e;
    border: 2px solid #2a2a55;
    border-radius: 10px;
    padding: 2px 8px;
    color: #e8e6f8;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', sans-serif;
    min-width: 140px;
    selection-background-color: rgba(124, 92, 252, 0.4);
    selection-color: #ffffff;
}

QSpinBox:hover, QDoubleSpinBox:hover {
    border-color: #3e3e72;
}

QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #7c5cfc;
    background-color: #1e1e46;
}

QSpinBox::up-button, QDoubleSpinBox::up-button {
    width: 0px;
    height: 0px;
    border: none;
}

QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 0px;
    height: 0px;
    border: none;
}

/* ===== 分组框（卡片式） ===== */
QGroupBox {
    background-color: transparent;
    border: none;
    border-radius: 0;
    padding: 0;
    margin-top: 0;
    margin-bottom: 0;
}

QGroupBox::title {
    color: #a89cff;
    font-weight: 600;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
    padding: 0;
    top: 0;
    left: 0;
    background-color: transparent;
}

/* ===== 日志区域 ===== */
QTextEdit#logViewer {
    background-color: #08081a;
    border: 1px solid #1e1e44;
    border-radius: 3px;
    color: #c0bff0;
    font-family: 'Microsoft YaHei', 'PingFang SC', 'Consolas', 'Cascadia Code', 'Courier New', monospace;
    font-size: 9pt;
    padding: 8px;
    selection-background-color: rgba(124, 92, 252, 0.3);
    selection-color: #ffffff;
}

/* ===== 进度条 ===== */
QProgressBar {
    background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 10px;
    text-align: center;
    color: #e0dff0;
    font-size: 10pt;
    font-weight: 600;
    min-height: 28px;
}

QProgressBar::chunk {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #7c5cfc, stop:0.5 #9075ff, stop:1 #a78bfa);
    border-radius: 9px;
    margin: 2px;
}

/* ===== 进度面板卡片 ===== */
QFrame#stepFrame {
    background-color: #13132b;
    border: 1px solid #222255;
    border-radius: 14px;
    padding: 16px;
}

QFrame#infoFrame {
    background-color: transparent;
    border: none;
    border-radius: 0;
    padding: 0;
}

QLabel#progressMainLabel {
    font-size: 14pt;
    font-weight: 700;
    color: #d0cff0;
    padding: 10px 12px;
    background-color: rgba(124, 92, 252, 0.08);
    border: 1px solid rgba(124, 92, 252, 0.2);
    border-radius: 10px;
}

QLabel#stepTitle {
    font-weight: 700;
    font-size: 11pt;
    color: #c0bff0;
    margin-bottom: 8px;
}

QLabel#detailLabel {
    font-size: 9pt;
    color: #8f8db8;
    font-weight: 400;
}

QLabel#timeLabel {
    font-size: 9pt;
    color: #7878b0;
}

/* ===== 步骤圆形指示器 ===== */
QLabel#stepCircle {
    font-size: 12px;
    font-weight: bold;
    text-align: center;
    padding: 0;
}

QLabel#stepName {
    color: #6666a0;
    font-size: 9pt;
    margin-top: 4px;
}

/* ===== 滚动区域 ===== */
QScrollArea {
    background-color: transparent;
    border: none;
}

QScrollArea QWidget {
    background-color: transparent;
}

/* ===== 滚动条 ===== */
QScrollBar:vertical {
    width: 20px;
    background-color: #0a0a14;
    margin: 4px;
    border-radius: 10px;
}

QScrollBar::handle:vertical {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #4a4a80, stop:0.5 #3a3a6a, stop:1 #2a2a55);
    border-radius: 10px;
    min-height: 44px;
    margin: 3px;
    border: 1px solid rgba(124, 92, 252, 0.2);
}

QScrollBar::handle:vertical:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #6a6aa0, stop:0.5 #5a5a8a, stop:1 #4a4a7a);
    border-color: rgba(124, 92, 252, 0.5);
}

QScrollBar::handle:vertical:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
        stop:0 #7c5cfc, stop:0.5 #6548d8, stop:1 #5a3de0);
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
    border: none;
}

QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background-color: rgba(124, 92, 252, 0.03);
    border-radius: 10px;
}

QScrollBar:horizontal {
    height: 20px;
    background-color: #0a0a14;
    margin: 4px;
    border-radius: 10px;
}

QScrollBar::handle:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #4a4a80, stop:0.5 #3a3a6a, stop:1 #2a2a55);
    border-radius: 10px;
    min-width: 44px;
    margin: 3px;
    border: 1px solid rgba(124, 92, 252, 0.2);
}

QScrollBar::handle:horizontal:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6a6aa0, stop:0.5 #5a5a8a, stop:1 #4a4a7a);
    border-color: rgba(124, 92, 252, 0.5);
}

QScrollBar::handle:horizontal:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #7c5cfc, stop:0.5 #6548d8, stop:1 #5a3de0);
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0;
    border: none;
}

QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background-color: rgba(124, 92, 252, 0.03);
    border-radius: 10px;
}

/* ===== 状态栏 ===== */
QStatusBar {
    background-color: #0d0d22;
    color: #7878b0;
    border-top: 1px solid #1e1e42;
    font-size: 9pt;
}

/* ===== 消息框 ===== */
QMessageBox,
QMessageBox QWidget {
    background-color: #151530;
}

QMessageBox QLabel,
QMessageBox QLabel#qt_msgbox_label,
QMessageBox QLabel#qt_msgbox_informativelabel {
    color: #f2f4f8;
    background-color: transparent;
    font-size: 10pt;
}

QMessageBox QPushButton {
    min-width: 110px;
    padding: 9px 20px;
}

/* ===== 分隔器 ===== */
QSplitter::handle {
    background-color: #222255;
    width: 2px;
    margin: 0 2px;
}

QSplitter::handle:hover {
    background-color: #7c5cfc;
}

/* ===== 工具提示 ===== */
QToolTip {
    background-color: #1a1a3e;
    color: #e0dff0;
    border: 1px solid #2a2a55;
    border-radius: 8px;
    padding: 6px 10px;
    font-size: 9pt;
}
"""

    @staticmethod
    def get_prototype_light_style():
        """原型图固定浅色主题。"""
        return f"""
QMainWindow, QWidget#appRoot {{ background: {Color.BG_PAGE}; }}
QWidget {{
    color: {Color.TEXT_PRIMARY};
    font-family: 'Microsoft YaHei', 'PingFang SC', 'Segoe UI', sans-serif;
    font-size: {FontSize.BASE}pt;
}}
QFrame#appHeader {{ background: {Color.BG_CARD}; border: none; }}
QLabel#appLogo {{
    background: transparent;
    border: 1.5px solid {Color.PRIMARY};
    border-radius: 8px;
}}
QLabel#appTitle, QLabel#appVersion {{
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.LG}pt;
}}
QLabel#appTitle {{ font-weight: 700; }}
QPushButton#titleActionButton {{
    background: transparent;
    border: none;
    color: {Color.TEXT_PRIMARY};
    padding: 2px 8px;
    min-width: 0;
    font-weight: 600;
}}
QPushButton#titleActionButton::menu-indicator {{ image: none; width: 0px; }}
QPushButton#titleActionButton:hover {{
    color: {Color.PRIMARY};
    background: #eee8dc;
    border-radius: {Radius.BUTTON}px;
}}
QFrame#workspaceFrame, QFrame#processRow {{ background: transparent; border: none; }}
QWidget#dramaPanel, QWidget#progressPanel, QFrame#sectionFrame, QFrame#configCard {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.CARD}px;
}}
QWidget#progressPanel {{
    border-radius: {Radius.CARD}px;
}}
QFrame#transportBar {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.CARD}px;
}}
QLabel#processTitle, QLabel#progressPanelTitle {{
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.BUTTON_TEXT}pt;
    font-weight: 700;
}}
QFrame#configCard:hover {{
    border-color: #c6b8a5;
}}
QLabel#panelTitle, QLabel#titleLabel, QLabel#cardTitle {{
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.CARD_TITLE}pt;
    font-weight: 700;
}}
QLabel#panelTitle {{
    padding-left: 2px;
}}
QLabel#fieldLabel {{ color: {Color.TEXT_PRIMARY}; font-weight: 600; }}
QLabel#subtitleLabel, QLabel#countLabel, QLabel#hintLabel,
QLabel#detailLabel, QLabel#timeLabel {{
    color: {Color.TEXT_SECONDARY};
    font-size: {FontSize.HINT_TEXT}pt;
}}
QLineEdit, QSpinBox {{
    background: {Color.BG_INPUT};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.INPUT}px;
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.INPUT_TEXT}pt;
    height: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0 8px;
    selection-background-color: {Color.PRIMARY};
    selection-color: #ffffff;
}}
QComboBox {{
    background: {Color.BG_INPUT};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.INPUT}px;
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.INPUT_TEXT}pt;
    height: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0 28px 0 8px;
}}
QLineEdit:hover, QSpinBox:hover {{ border-color: #c7b8a5; }}
QLineEdit:focus, QSpinBox:focus {{ border-color: {Color.PRIMARY}; background: {Color.BG_CARD}; }}
QComboBox:hover {{ border-color: #c7b8a5; }}
QComboBox:focus {{ border-color: {Color.PRIMARY}; background: {Color.BG_CARD}; }}
QSpinBox::up-button, QSpinBox::down-button {{
    width: 18px;
    border: none;
    background: transparent;
}}
QPushButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: 8px;
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.BUTTON_TEXT}pt;
    min-height: {ControlSize.BUTTON_DEFAULT}px;
    padding: 3px 11px;
    font-weight: 600;
}}
QPushButton:hover {{
    border-color: #8eb5f5;
    background: {Color.PRIMARY_SOFT};
    color: {Color.PRIMARY_HOVER};
}}
QPushButton:pressed {{
    background: {Color.PRIMARY_TINT};
    border-color: {Color.PRIMARY};
}}
QPushButton:focus {{
    border: 1px solid {Color.PRIMARY};
    background: {Color.PRIMARY_SOFT};
}}
QPushButton:disabled {{
    background: {Color.DISABLED_BG};
    border-color: {Color.BORDER};
    color: {Color.DISABLED_TEXT};
}}
QPushButton#startBtn {{
    background: {Color.PRIMARY};
    border-color: {Color.PRIMARY};
    color: #ffffff;
    min-width: 160px;
    min-height: 30px;
    font-weight: 700;
}}
QPushButton#startBtn:hover {{ background: {Color.PRIMARY_HOVER}; }}
QPushButton#stopBtn {{
    background: {Color.DISABLED_BG};
    color: {Color.DISABLED_TEXT};
    border-color: {Color.BORDER};
    min-width: 160px;
    min-height: 30px;
}}
QPushButton#stopBtn:enabled {{
    background: #fff3ed;
    color: {Color.ERROR};
    border-color: #f4c7bb;
}}
QPushButton#stopBtn:enabled:hover {{
    background: #ffe8de;
    border-color: #f9736b;
}}
QPushButton#openOutputBtn {{
    background: {Color.BG_CARD};
    min-width: 160px;
    min-height: 30px;
}}
QPushButton#ghostButton, QPushButton#dramaRootBtn, QPushButton#dramaSelectBtn {{
    color: {Color.PRIMARY};
    border-color: {Color.BORDER};
    background: {Color.BG_CARD};
}}
QPushButton#ghostButton {{ min-height: 24px; padding: 1px 12px; border-radius: 7px; }}
QPushButton#dramaRootBtn {{
    border-color: {Color.PRIMARY};
    background: {Color.BG_CARD};
}}
QPushButton#dramaRootBtn:hover, QPushButton#ghostButton:hover, QPushButton#dramaSelectBtn:hover {{
    background: {Color.PRIMARY_SOFT};
    border-color: {Color.PRIMARY};
}}
QPushButton#modeButton, QToolButton#modeButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.BUTTON}px;
    color: {Color.TEXT_PRIMARY};
    text-align: center;
    padding: 4px 10px;
    icon-size: 24px;
    font-size: {FontSize.SM}pt;
}}
QPushButton#modeButton:hover, QToolButton#modeButton:hover {{
    background: #f0e8da;
    border-color: #c8b8a1;
}}
QPushButton#modeButton:checked, QToolButton#modeButton:checked {{
    background: #fff1d6;
    border: 1px solid {Color.PRIMARY};
    color: {Color.PRIMARY_HOVER};
}}
QToolButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: 8px;
    color: {Color.TEXT_PRIMARY};
    min-width: 30px;
    min-height: 30px;
    padding: 3px 8px;
}}
QToolButton:hover {{ background: {Color.PRIMARY_SOFT}; border-color: #8eb5f5; }}
QToolButton:pressed, QToolButton:checked {{ background: {Color.PRIMARY_TINT}; border-color: {Color.PRIMARY}; }}
QListWidget {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.CARD}px;
    padding: {Spacing.SM}px;
    outline: none;
}}
QListWidget::item {{
    background: {Color.BG_CARD};
    border-bottom: 1px solid {Color.DIVIDER};
    padding: 7px 8px;
    min-height: 52px;
}}
QListWidget::item:hover {{ background: #f1eadf; color: {Color.TEXT_PRIMARY}; }}
QListWidget::item:selected {{
    background: {Color.PRIMARY_SOFT};
    color: {Color.TEXT_PRIMARY};
    border-left: 3px solid {Color.PRIMARY};
}}
QCheckBox {{ color: {Color.TEXT_PRIMARY}; spacing: {Spacing.SM}px; }}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1px solid #b7c3d6;
    background: {Color.BG_CARD};
}}
QCheckBox::indicator:hover {{ border-color: {Color.PRIMARY}; }}
QCheckBox::indicator:checked {{ background: {Color.PRIMARY}; border-color: {Color.PRIMARY}; }}
QCheckBox#watermarkEnabledCheck {{ spacing: 7px; min-height: 26px; }}
QCheckBox#watermarkEnabledCheck::indicator {{ width: 18px; height: 18px; border-radius: 6px; }}
QCheckBox#watermarkEnabledCheck::indicator:checked {{ background: {Color.PRIMARY}; border: 2px solid {Color.PRIMARY}; border-radius: 6px; }}
QRadioButton {{ color: {Color.TEXT_PRIMARY}; spacing: {Spacing.SM}px; min-height: 22px; }}
QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 9px;
    border: 1px solid #aebbd0;
    background: {Color.BG_CARD};
}}
QRadioButton::indicator:checked {{ border: 5px solid {Color.PRIMARY}; background: {Color.BG_CARD}; }}
QRadioButton::indicator:checked {{ border-radius: 9px; }}
QRadioButton#resolutionSourceRadio, QRadioButton#resolutionPresetRadio, QRadioButton#resolutionCustomRadio {{
    padding: 0 4px 0 2px;
    border-radius: 7px;
}}
QRadioButton#resolutionSourceRadio:hover, QRadioButton#resolutionPresetRadio:hover, QRadioButton#resolutionCustomRadio:hover {{
    background: {Color.PRIMARY_SOFT};
}}
QLabel#watermarkPreview {{
    background: #f4eee4;
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.INPUT}px;
    color: {Color.TEXT_SECONDARY};
}}
QLabel#watermarkTemplateLabel {{ color: {Color.TEXT_PRIMARY}; }}
QLabel#progressMainLabel {{
    background: transparent;
    border: none;
    color: {Color.TEXT_PRIMARY};
    font-weight: 700;
    padding: 0;
}}
QLabel#progressPanelTitle {{
    padding-left: 0;
}}
QFrame#infoFrame {{ background: transparent; border: none; }}
QTextEdit#logViewer {{
    background: {Color.BG_INPUT};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.CARD}px;
    color: {Color.TEXT_PRIMARY};
    padding: 7px 9px;
    font-family: 'Microsoft YaHei', 'Cascadia Code', 'Consolas', monospace;
    font-size: {FontSize.HINT_TEXT}pt;
}}
QProgressBar {{
    background: #eee2cf;
    border: none;
    border-radius: 5px;
    color: {Color.TEXT_SECONDARY};
}}
QSplitter#contentSplitter::handle {{ background: transparent; width: 10px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{
    background: {Color.BORDER};
    border-radius: 5px;
    min-height: 40px;
}}
QScrollBar::handle:vertical:hover {{
    background: #c7b8a5;
}}
QStatusBar {{
    background: {Color.BG_PAGE};
    color: {Color.TEXT_SECONDARY};
    border-top: 1px solid {Color.DIVIDER};
}}
QDialog, QMessageBox {{
    background: {Color.BG_PAGE};
    color: {Color.TEXT_PRIMARY};
}}
QDialog QWidget, QMessageBox QWidget {{
    color: {Color.TEXT_PRIMARY};
}}
QMessageBox QLabel,
QMessageBox QLabel#qt_msgbox_label,
QMessageBox QLabel#qt_msgbox_informativelabel {{
    background: transparent;
    color: {Color.TEXT_PRIMARY};
    font-size: {FontSize.BASE}pt;
}}
QMessageBox QPushButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.BUTTON}px;
    color: {Color.TEXT_PRIMARY};
    min-width: 72px;
    min-height: 30px;
    padding: 2px 14px;
}}
QMessageBox QPushButton:hover {{
    background: {Color.PRIMARY_SOFT};
    border-color: {Color.PRIMARY};
    color: {Color.PRIMARY_HOVER};
}}
QLabel#dialogTitle {{
    font-size: {FontSize.XXXL}pt;
    font-weight: 700;
    color: {Color.TEXT_PRIMARY};
}}
QDialog#apiKeyDialog {{
    background: {Color.BG_PAGE};
}}
QFrame#apiKeyDialogPanel {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.CARD}px;
}}
QLabel#dialogSubtitle {{
    color: {Color.TEXT_SECONDARY};
    font-size: {FontSize.BASE}pt;
}}
QLineEdit#apiKeyEdit {{
    background: {Color.BG_INPUT};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.INPUT}px;
    padding: 6px 12px;
    min-height: {ControlSize.INPUT_LARGE}px;
}}
QLineEdit#apiKeyEdit:focus {{ border-color: {Color.PRIMARY}; }}
QLabel#apiKeyNotice {{
    background: #f8f0df;
    border: 1px solid #e6d3b8;
    border-radius: {Radius.INPUT}px;
    color: {Color.TEXT_SECONDARY};
    padding: 8px 10px;
}}
QPushButton#apiVisibilityButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.BUTTON}px;
    color: {Color.PRIMARY};
    min-width: 96px;
    min-height: 32px;
    padding: 0;
}}
QPushButton#apiVisibilityButton:hover {{
    background: #f0e8da;
    border-color: {Color.PRIMARY};
}}
QPushButton#dialogPrimaryButton {{
    background: {Color.PRIMARY};
    border: 1px solid {Color.PRIMARY_HOVER};
    border-radius: {Radius.BUTTON}px;
    color: #ffffff;
    min-width: 88px;
    min-height: 34px;
    padding: 0;
}}
QPushButton#dialogPrimaryButton:hover {{
    background: {Color.PRIMARY_HOVER};
}}
QPushButton#dialogSecondaryButton {{
    background: {Color.BG_CARD};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.BUTTON}px;
    color: {Color.TEXT_PRIMARY};
    min-width: 88px;
    min-height: 34px;
    padding: 0;
}}
QPushButton#dialogSecondaryButton:hover {{
    background: #f0e8da;
    border-color: {Color.BORDER_HOVER};
    color: {Color.PRIMARY};
}}
QLineEdit#pathLineEdit {{
    background: {Color.BG_INPUT};
    border: 1px solid {Color.BORDER};
    border-radius: {Radius.INPUT}px;
    height: 26px;
    min-height: 26px;
    max-height: 26px;
    padding: 0 8px;
}}
QPushButton#ghostButton:hover {{
    background: #f0e8da;
    border-color: {Color.PRIMARY};
    color: {Color.PRIMARY_HOVER};
}}
QPushButton#dialogActionButton {{
    min-width: 78px;
    min-height: 30px;
    padding: 0;
}}
QLabel#arrowLabel {{
    color: {Color.TEXT_PLACEHOLDER};
    font-size: {FontSize.XL}pt;
}}
"""

    @staticmethod
    def get_light_style():
        """Soft Pearl 浅色主题"""
        return """
/* ============================================================
   Soft Pearl — 柔和珍珠白基调
   背景 #f5f4fa → 表面 #ffffff → 输入 #faf9ff → 悬停 #f0eff8
   主色 #6d5dfc  成功 #10b981  警告 #f59e0b  危险 #ef4444
   ============================================================ */

/* ===== 全局基础 ===== */
QMainWindow {
    background-color: #f5f4fa;
}

QWidget {
    color: #2a2840;
    font-family: 'Microsoft YaHei', 'PingFang SC', 'SimHei', 'Segoe UI', sans-serif;
    font-size: 10pt;
}

/* ===== 菜单栏 ===== */
QMenuBar {
    background-color: #faf9ff;
    color: #3a3860;
    padding: 2px 0;
    border-bottom: 1px solid #e0dff0;
}

QMenuBar::item {
    padding: 8px 16px;
    border-radius: 6px;
    margin: 2px 4px;
}

QMenuBar::item:selected {
    background-color: rgba(109, 93, 252, 0.12);
}

QMenu {
    background-color: #ffffff;
    color: #2a2840;
    border: 1px solid #e0dff0;
    border-radius: 10px;
    padding: 6px;
}

QMenu::item {
    color: #2a2840;
    padding: 8px 28px;
    margin: 2px 6px;
    border-radius: 6px;
    min-width: 140px;
}

QMenu::item:selected {
    background-color: rgba(109, 93, 252, 0.1);
    color: #4a38c8;
}

QMenu::separator {
    height: 1px;
    background-color: #e0dff0;
    margin: 4px 12px;
}

/* ===== 通用按钮 ===== */
QPushButton {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6d5dfc, stop:1 #5a4ad8);
    color: #ffffff;
    border: 1px solid rgba(109, 93, 252, 0.3);
    border-radius: 10px;
    padding: 10px 20px;
    font-size: 11pt;
    font-weight: 500;
    min-width: 100px;
    font-family: 'Microsoft YaHei', sans-serif;
}

QPushButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8070ff, stop:1 #6d5dfc);
    border-color: rgba(128, 112, 255, 0.5);
}

QPushButton:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #4a3acc, stop:1 #3a2ab8);
    border-color: rgba(74, 58, 204, 0.7);
    padding: 11px 23px 9px 25px;
}

QPushButton:disabled {
    background-color: #e0dff0;
    color: #a0a0c0;
    border: 1px solid #d0cfe0;
}

/* ===== 主操作按钮 ===== */
QPushButton#startBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #10b981, stop:1 #059669);
    border: 1px solid rgba(16, 185, 129, 0.3);
    font-size: 12pt;
    font-weight: 600;
    min-width: 170px;
    padding: 10px 24px;
}

QPushButton#startBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #20d999, stop:1 #10b981);
    border-color: rgba(32, 217, 153, 0.5);
}

QPushButton#startBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #047857, stop:1 #065f46);
}

QPushButton#stopBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #f87171, stop:1 #ef4444);
    border: 1px solid rgba(248, 113, 113, 0.3);
    font-size: 12pt;
    font-weight: 600;
    min-width: 140px;
    padding: 10px 24px;
}

QPushButton#stopBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #f98b8b, stop:1 #f87171);
    border-color: rgba(249, 139, 139, 0.5);
}

QPushButton#stopBtn:pressed {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #dc2626, stop:1 #b91c1c);
}

QPushButton#stopBtn:disabled {
    background-color: #fce4e4;
    color: #c09090;
    border: 1px solid #f0d0d0;
}

QPushButton#openOutputBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8888b8, stop:1 #7878a8);
    border: 1px solid rgba(136, 136, 184, 0.3);
    font-size: 12pt;
    font-weight: 500;
    min-width: 150px;
    padding: 10px 24px;
}

QPushButton#openOutputBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #a0a0d0, stop:1 #9090c0);
    border-color: rgba(160, 160, 208, 0.5);
}

QPushButton#selectBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #e8e6f8, stop:1 #d8d6f0);
    border: 1px solid #c8c6e0;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 9pt;
    min-width: 56px;
    max-width: 64px;
    font-weight: 700;
    color: #000000 !important;
}

QPushButton#selectBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6d5dfc, stop:1 #5a4ad8);
    border-color: rgba(109, 93, 252, 0.4);
    color: #ffffff !important;
}

QPushButton#dramaSelectBtn {
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 10pt;
    min-width: 100px;
    font-weight: 500;
}

QPushButton#dramaRootBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6d5dfc, stop:1 #5a4ad8);
    border: 1px solid rgba(109, 93, 252, 0.3);
    border-radius: 8px;
    padding: 8px 16px;
    font-size: 10pt;
    min-width: 120px;
    font-weight: 600;
}

QPushButton#dramaRootBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #8070ff, stop:1 #6d5dfc);
}

/* ===== 刷新/分页按钮 ===== */
QPushButton#refreshBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #e8e6f8, stop:1 #d8d6f0);
    border: 1px solid #c8c6e0;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    color: #4a38c8;
    min-width: 70px;
    font-weight: 500;
}

QPushButton#refreshBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6d5dfc, stop:1 #5a4ad8);
    color: #ffffff;
    border-color: rgba(109, 93, 252, 0.4);
}

QPushButton#pageBtn {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #e8e6f8, stop:1 #d8d6f0);
    border: 1px solid #c8c6e0;
    border-radius: 8px;
    padding: 6px 14px;
    font-size: 9pt;
    color: #4a38c8;
    min-width: 80px;
    font-weight: 500;
}

QPushButton#pageBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #6d5dfc, stop:1 #5a4ad8);
    color: #ffffff;
    border-color: rgba(109, 93, 252, 0.4);
}

QPushButton#pageBtn:disabled {
    background-color: #f0eff8;
    color: #b0b0c8;
    border: 1px solid #e0dff0;
}

/* ===== 标签 ===== */
QLabel {
    color: #2a2840;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', sans-serif;
}

QLabel#titleLabel {
    font-size: 12pt;
    font-weight: 700;
    color: #1a1830;
}

QLabel#subtitleLabel {
    color: #6868a0;
    font-size: 9pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
}

QLabel#countLabel {
    color: #7878a8;
    font-size: 10pt;
}

/* ===== Tab 标签页 ===== */
QTabWidget#rightTabWidget::pane {
    border: 1px solid #e0dff0;
    border-radius: 10px;
    background-color: #ffffff;
    top: -1px;
}

QTabWidget#rightTabWidget::tab-bar {
    alignment: left;
}

QTabWidget#rightTabWidget QTabBar::tab {
    background-color: #f0eff8;
    color: #6868a0;
    border: 1px solid #e0dff0;
    border-bottom: none;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    padding: 10px 20px;
    margin-right: 2px;
    font-size: 10pt;
    font-weight: 500;
    min-width: 80px;
}

QTabWidget#rightTabWidget QTabBar::tab:hover {
    background-color: #e8e6f8;
    color: #4a38c8;
}

QTabWidget#rightTabWidget QTabBar::tab:selected {
    background-color: #ffffff;
    color: #4a38c8;
    border-color: #6d5dfc;
    border-bottom: 2px solid #ffffff;
    font-weight: 600;
}

/* ===== 统计面板卡片 ===== */
QFrame#statSectionFrame {
    background-color: #ffffff;
    border: 1px solid #e0dff0;
    border-radius: 12px;
}

QLabel#sectionTitle {
    font-size: 11pt;
    font-weight: 600;
    color: #4a38c8;
}

QFrame#statCard {
    background-color: #f8f7ff;
    border: 1px solid #e8e6f8;
    border-radius: 10px;
}

QLabel#statLabel {
    font-size: 9pt;
    color: #7878a8;
}

QLabel#statValue {
    font-size: 20pt;
    font-weight: 700;
}

QLabel#statUnit {
    font-size: 10pt;
    color: #9898c0;
}

QLabel#hintLabel {
    font-size: 9pt;
    color: #a0a0c0;
}

/* ===== 任务历史面板 ===== */
QFrame#taskStatsFrame {
    background-color: #ffffff;
    border: 1px solid #e0dff0;
    border-radius: 10px;
}

QLabel#taskStatLabel {
    font-size: 10pt;
    font-weight: 600;
    color: #4a38c8;
}

QLabel#taskStatSuccess {
    font-size: 10pt;
    font-weight: 600;
    color: #10b981;
}

QLabel#taskStatFailed {
    font-size: 10pt;
    font-weight: 600;
    color: #ef4444;
}

QLabel#taskStatRunning {
    font-size: 10pt;
    font-weight: 600;
    color: #3b82f6;
}

QLabel#pageLabel {
    font-size: 9pt;
    color: #7878a8;
}

/* ===== 表格 ===== */
QTableWidget {
    background-color: #ffffff;
    alternate-background-color: #faf9ff;
    border: 1px solid #e0dff0;
    border-radius: 10px;
    gridline-color: #f0eff8;
    color: #2a2840;
    font-size: 10pt;
    selection-background-color: rgba(109, 93, 252, 0.08);
    selection-color: #2a2840;
    outline: none;
}

QTableWidget::item {
    padding: 8px 12px;
    border-bottom: 1px solid #f0eff8;
}

QTableWidget::item:hover {
    background-color: #f5f4fa;
}

QTableWidget::item:selected {
    background-color: rgba(109, 93, 252, 0.1);
}

QHeaderView::section {
    background-color: #f5f4fa;
    color: #4a38c8;
    border: none;
    border-bottom: 2px solid #e0dff0;
    border-right: 1px solid #f0eff8;
    padding: 10px 12px;
    font-size: 10pt;
    font-weight: 600;
}

QHeaderView::section:hover {
    background-color: #e8e6f8;
    color: #3a28b8;
}

/* ===== 列表 ===== */
QListWidget {
    background-color: #ffffff;
    border: 1px solid #e0dff0;
    border-radius: 10px;
    padding: 4px;
    outline: none;
    color: #2a2840;
    font-size: 10pt;
}

QListWidget::item {
    padding: 10px 14px;
    margin: 2px 4px;
    border-radius: 8px;
    border: 1px solid transparent;
}

QListWidget::item:hover {
    background-color: #f0eff8;
    border: 1px solid #d8d6f0;
}

QListWidget::item:selected {
    background-color: rgba(109, 93, 252, 0.1);
    border: 1px solid rgba(109, 93, 252, 0.25);
    color: #4a38c8;
}

/* ===== 复选框 ===== */
QCheckBox {
    color: #2a2840;
    font-size: 10pt;
    spacing: 8px;
}

QCheckBox::indicator {
    width: 22px;
    height: 22px;
    border-radius: 6px;
    background-color: #ffffff;
    border: 2px solid #c8c8d8;
}

QCheckBox::indicator:hover {
    border-color: #6d5dfc;
}

QCheckBox::indicator:checked {
    background-color: #6d5dfc;
    border-color: #6d5dfc;
}

/* ===== 单行输入框 ===== */
QLineEdit {
    background-color: #faf9ff;
    border: 2px solid #d8d6f0;
    border-radius: 10px;
    padding: 2px 8px;
    color: #1a1830;
    font-size: 10pt;
    font-family: 'Microsoft YaHei', 'Segoe UI', 'Consolas', monospace;
    selection-background-color: rgba(109, 93, 252, 0.4);
    selection-color: #ffffff;
}

QLineEdit:hover {
    border-color: #c8c6e0;
}

QLineEdit:focus {
    border-color: #6d5dfc;
    background-color: #ffffff;
}

QLineEdit::placeholder {
    color: #a8a8c8;
    font-size: 10pt;
    font-style: italic;
}

/* ===== 分组框 ===== */
QGroupBox {
    background-color: transparent;
    border: none;
    border-radius: 0;
    margin-top: 0;
    padding-top: 0;
}

QGroupBox::title {
    color: #4a38c8;
    font-size: 9pt;
    font-weight: 600;
    padding: 0;
    left: 0;
    top: 0;
    background-color: transparent;
    border: none;
    border-radius: 0;
}

/* ===== 下拉框 ===== */
QComboBox {
    background-color: #faf9ff;
    border: 2px solid #d8d6f0;
    border-radius: 10px;
    padding: 2px 34px 2px 10px;
    color: #1a1830;
    font-size: 10pt;
    min-height: 28px;
    selection-background-color: rgba(109, 93, 252, 0.22);
}

QComboBox:hover {
    border-color: #c8c6e0;
}

QComboBox:focus {
    border-color: #6d5dfc;
    background-color: #ffffff;
}

QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 30px;
    border-left: 1px solid #d8d6f0;
    border-top-right-radius: 9px;
    border-bottom-right-radius: 9px;
    background-color: #f8f7ff;
}

QComboBox::down-arrow {
    image: none;
    width: 0;
    height: 0;
    border-left: 5px solid transparent;
    border-right: 5px solid transparent;
    border-top: 6px solid #6868a0;
    margin-right: 10px;
}

QComboBox QAbstractItemView {
    background-color: #ffffff;
    border: 1px solid #d8d6f0;
    border-radius: 8px;
    color: #1a1830;
    selection-background-color: rgba(109, 93, 252, 0.14);
    selection-color: #1a1830;
    outline: none;
}

/* ===== 进度与日志区域 ===== */
QFrame#stepFrame {
    background-color: #ffffff;
    border: 1px solid #e0dff0;
    border-radius: 14px;
}

QFrame#infoFrame {
    background-color: transparent;
    border: none;
    border-radius: 0;
}

QLabel#progressMainLabel {
    font-size: 13pt;
    font-weight: 700;
    color: #1a1830;
    padding: 10px 12px;
    background-color: rgba(109, 93, 252, 0.07);
    border: 1px solid rgba(109, 93, 252, 0.16);
    border-radius: 10px;
}

QLabel#detailLabel {
    color: #6868a0;
}

QLabel#timeLabel {
    color: #6868a0;
}

QTextEdit#logViewer {
    background-color: #ffffff;
    border: 1px solid #d8d6f0;
    border-radius: 10px;
    color: #334155;
    font-family: 'Microsoft YaHei', 'PingFang SC', 'Consolas', 'Cascadia Code', 'Courier New', monospace;
    font-size: 9pt;
    padding: 8px;
    selection-background-color: rgba(109, 93, 252, 0.22);
    selection-color: #1a1830;
}

QScrollBar:horizontal {
    background-color: #ffffff;
    height: 8px;
    border-radius: 4px;
}

QScrollBar::handle:horizontal {
    background-color: #c8c6e0;
    border-radius: 4px;
}

QScrollBar::handle:horizontal:hover {
    background-color: #9c94d8;
}

/* ===== 消息框 ===== */
QMessageBox,
QMessageBox QWidget {
    background-color: #f8fafc;
}

QMessageBox QLabel,
QMessageBox QLabel#qt_msgbox_label,
QMessageBox QLabel#qt_msgbox_informativelabel {
    color: #1e293b;
    background-color: transparent;
    font-size: 10pt;
}

QMessageBox QPushButton {
    min-width: 110px;
    padding: 9px 20px;
}
"""

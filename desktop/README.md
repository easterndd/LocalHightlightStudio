# 高光视频处理工具 - 前端

基于 PyQt6 的桌面前端，用于调用后端视频处理管道，实现短剧高光剪辑功能。

## 📋 功能特性

- 🎬 **视频文件管理与预览**：支持 MP4/MOV/AVI/MKV/FLV 格式
- ⚙️ **参数配置**：片尾文件夹、时长范围、输出数量等
- 📊 **实时进度显示**：进度条和日志实时更新
- 📝 **日志查看**：详细的处理日志记录
- 📱 **任务历史**：查看历史处理记录
- 📈 **统计面板**：任务统计数据展示
- 🔄 **重新计算模式**：使用已有时间轴重新处理
- 🚀 **一键打包**：支持打包为独立 .exe 文件

## 📁 项目结构

```
front_project/
├── main.py                      # 程序入口，初始化 Qt 应用
├── requirements.txt             # Python 依赖列表
├── build.spec                   # PyInstaller 打包配置
├── version_info.txt             # 版本信息
├── ui/
│   ├── main_window.py           # 主窗口
│   ├── styles/
│   │   ├── dark_style.py        # 暗色主题样式
│   │   └── theme_manager.py     # 主题管理
│   ├── dialogs/
│   │   └── recalc_timeline_dialog.py  # 重新计算对话框
│   └── widgets/
│       ├── video_list_widget.py # 视频列表组件
│       ├── config_panel.py      # 配置面板
│       ├── progress_panel.py    # 进度面板
│       ├── log_viewer.py        # 日志查看器
│       ├── task_history.py      # 任务历史组件
│       ├── statistics_panel.py  # 统计面板
│       └── drama_folder_widget.py # 剧集文件夹选择
├── core/
│   ├── config_manager.py        # 配置文件管理
│   ├── pipeline_controller.py   # Pipeline 控制器
│   ├── api_client.py            # API 客户端（与服务端通信）
│   ├── timeline_processor.py    # 时间轴处理器
└── back_project/                # 后端脚本（打包进 EXE）
    ├── pipeline.py              # 视频处理管道
    ├── video_utils.py           # 视频处理工具
    ├── coze_api.py              # Coze API 封装
    ├── utils.py                 # 通用工具函数
    └── config.py                # 后端配置
```

## 🛠️ 安装依赖

### 环境要求

| 项目 | 最低要求 | 推荐配置 |
|------|---------|---------|
| Python | >= 3.10 | >= 3.12 |
| 操作系统 | Windows 10 64位 | Windows 11 64位 |
| 内存 | 8GB | 16GB |
| 显卡 | NVIDIA GTX 1050 | NVIDIA RTX 2060+ |

### 安装步骤

```bash
# 进入项目目录
cd front_project

# 创建虚拟环境（推荐）
python -m venv venv
venv\Scripts\activate  # Windows

# 安装依赖
pip install -r requirements.txt

# 可选：安装 PyTorch（用于 CUDA 检测）
# pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
```

## 🚀 运行

### 开发模式

```bash
# 确保虚拟环境已激活
venv\Scripts\activate

# 运行程序
python main.py
```

### 生产环境

```bash
# 使用 nohup 后台运行（不推荐，此为桌面应用）
python main.py
```

## 📦 打包为 .exe

### 方式一：使用 build.spec（推荐）

```bash
# 确保已安装 pyinstaller
pip install pyinstaller>=6.0.0

# 执行打包
pyinstaller --clean --noconfirm build.spec
```

打包后的文件位于 `dist/HighlightEditor/` 目录。

### 打包输出结构

```
dist/
└── HighlightEditor/
    ├── HighlightEditor.exe      # 主程序
    ├── ffmpeg-8.1-essentials_build/  # FFmpeg 工具
    ├── certifi/                  # SSL 证书
    └── config.json               # 配置文件（首次运行生成）
```

### 单文件打包

如需单文件模式，修改 `build.spec` 文件中的 `EXE` 部分：

```python
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name='HighlightEditor',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,               # 设为 False 不显示控制台
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    onefile=True                 # 单文件模式
)
```

## 📝 使用说明

### 基本流程

1. **选择输入目录**：点击"选择文件夹"或使用快捷键 `Ctrl+I`
2. **配置参数**：
   - 片尾文件夹：选择要按片段轮询追加的片尾视频文件夹（可选）
   - 最大片段数：设置期望生成的高光视频数量
   - 重新计算模式：勾选后跳过 Coze API 调用，使用已有时间轴
3. **开始处理**：点击"▶ 开始处理"按钮
4. **查看进度**：在进度面板和日志查看器中实时查看处理进度
5. **查看结果**：处理完成后自动打开输出目录

### 参数说明

| 参数 | 说明 | 默认值 |
|------|------|-------|
| 输入目录 | 包含待处理视频的文件夹 | 无 |
| 片尾文件夹 | 按片段轮询追加到高光视频末尾的视频文件夹 | 无 |
| 最大片段数 | 期望生成的高光视频数量 | 60 |
| 重新计算模式 | 是否跳过 Coze API 调用 | False |

### 处理流程

```
输入目录选择
    ↓
环境检测（FFmpeg、GPU）
    ↓
视频预处理（解码、分析）
    ↓
AI 高光分析（Coze API）
    ↓
视频切割（按时间轴）
    ↓
水印添加（可选）
    ↓
片尾添加（可选）
    ↓
完成并输出结果
```

## ⌨️ 快捷键

| 快捷键 | 功能 |
|--------|------|
| `Ctrl+I` | 选择输入目录 |
| `Ctrl+E` | 选择片尾文件夹 |
| `Ctrl+Q` | 退出程序 |
| `Ctrl+S` | 打开统计面板 |
| `Ctrl+H` | 打开任务历史 |

## ⚙️ 配置文件

配置文件位于程序同目录下的 `config.json`：

```json
{
  "input_dir": "D:\\input_video",
  "ending_folder": "D:\\endings",
  "max_clips": 60,
  "skip_api": false,
  "ffmpeg_path": "",
  "coze_api_key": "your_api_key",
  "server_url": "http://47.77.214.166:5002/api/"
}
```

### 配置项说明

| 配置项 | 说明 |
|--------|------|
| `input_dir` | 上次使用的输入目录 |
| `ending_folder` | 上次使用的片尾文件夹路径 |
| `max_clips` | 最大输出片段数 |
| `skip_api` | 是否跳过 Coze API 调用 |
| `ffmpeg_path` | FFmpeg 路径（留空自动检测） |
| `coze_api_key` | Coze API 密钥 |
| `server_url` | 后端服务地址 |

## 📡 后端服务配置

前端需要连接到后端 Flask 服务：

- **服务地址**：`http://47.77.214.166:5002/api/`
- **健康检查**：`http://47.77.214.166:5002/api/health`
- **接口文档**：参见 `项目交付材料清单.md`

## 🔧 故障排除

### FFmpeg 未找到

- 确保 `ffmpeg-8.1-essentials_build/bin/ffmpeg.exe` 存在
- 或在设置中手动指定 FFmpeg 路径
- 首次运行会自动解压内置的 FFmpeg

### CUDA 不可用

- 检查 NVIDIA 驱动是否安装
- 确保 CUDA Toolkit 已安装
- 程序会自动降级到 CPU 编码

### Coze API 调用失败

- 检查网络连接
- 确认 API Key 有效
- 可勾选"重新计算模式"使用已有时间轴

### 无法连接到服务器

- 检查网络连接
- 确认服务器端口 5002 未被防火墙阻止
- 访问 `http://47.77.214.166:5002/api/health` 检查服务器状态

### 程序闪退

- 以管理员身份运行
- 查看程序目录下的 `app.log` 文件
- 检查系统是否安装了最新的 VC++ 运行库

### 杀毒软件误报

- 将 `HighlightEditor.exe` 添加到杀毒软件白名单
- 360安全卫士：防护中心 → 信任与阻止 → 信任列表
- Windows Defender：病毒和威胁防护 → 管理设置 → 排除项

## 📄 许可证

MIT License

## 📞 联系方式

如有问题，请联系开发团队。

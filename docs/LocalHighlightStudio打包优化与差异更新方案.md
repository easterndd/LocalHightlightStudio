# LocalHighlightStudio 打包优化与差异更新方案

## 1. 文档目标

本文用于明确 LocalHighlightStudio 后续的 Windows 打包、安装、更新和图标定制方案，重点解决以下问题：

- 区分安装器和主程序的职责；
- 减少重复依赖和发布包体积；
- 提高日常迭代时的构建速度；
- 支持桌面端、后端、FFmpeg 和模型的组件化更新；
- 为后续自动更新、差异化更新和版本回滚预留能力；
- 统一主程序、窗口、任务栏、快捷方式和安装器图标。

## 2. 当前打包现状

当前默认构建命令为：

```powershell
python tools\build_release.py
```

默认产物是一个可直接运行的目录：

```text
dist/LocalHighlightStudio/
├─ LocalHighlightStudio.exe
├─ _internal/
├─ sidecar/
├─ models/
├─ ffmpeg/
├─ .env
└─ manifest.json
```

其中 `LocalHighlightStudio.exe` 是程序入口，但不能脱离同目录下的 `_internal`、`sidecar`、`models` 和 `ffmpeg` 单独运行。

旧版 `--full` 参数仍可兼容调用：

```powershell
python tools\build_release.py --full
```

该参数现在等价于“离线渠道 + 便携 ZIP”，不再生成追加超大 payload 的单文件程序。正式交付使用安装器 EXE，免安装交付使用便携 ZIP。

根据现有产物检查，发布目录总大小约为 2.9 GB：

| 组件 | 约占用空间 | 现状 |
|---|---:|---|
| `models/` | 1.24 GB | SenseVoice、CLIP、YOLO 模型 |
| `sidecar/` | 1.23 GB | FastAPI 和本地 AI 运行时 |
| 桌面端 `_internal/` | 1.19 GB | 错误包含大量后端 AI 依赖 |
| `ffmpeg/` | 252 MB | FFmpeg 和 FFprobe |
| `LocalHighlightStudio.exe` | 70 MB | PyQt 桌面入口 |

当前最明显的问题是桌面端 `_internal/` 中包含 Torch、OpenCV、SciPy、ONNX Runtime、llvmlite 等后端依赖，造成桌面端与 sidecar 重复打包。此外，sidecar 内部也存在部分重复动态库。

## 3. 推荐的最终交付形态

推荐采用以下产品形态：

```text
用户下载：LocalHighlightStudio-Setup-1.0.0.exe
                         │
                         ▼
安装目录：%LOCALAPPDATA%\Programs\LocalHighlightStudio\
├─ LocalHighlightStudio.exe
├─ _internal/
├─ sidecar/
├─ ffmpeg/
├─ models/
├─ data/
├─ manifest.json
└─ updater.exe
```

也就是说：

- 用户下载的是一个安装器 `.exe`；
- 安装完成后实际得到一个程序目录；
- 用户日常启动的是安装目录中的 `LocalHighlightStudio.exe`；
- 后续更新由主程序调用 `updater.exe` 完成；
- 安装器只用于首次安装、完整升级、修复安装和卸载。

### 3.1 安装器与主程序的区别

| 文件 | 主要职责 | 使用时机 |
|---|---|---|
| `LocalHighlightStudio-Setup-1.0.0.exe` | 解压程序文件、选择安装目录、创建快捷方式、注册卸载信息 | 首次安装或完整升级 |
| `LocalHighlightStudio.exe` | 启动 PyQt 桌面界面，并拉起 FastAPI sidecar | 每次使用软件 |
| `updater.exe` | 检查版本、下载更新、停止进程、替换文件、失败回滚和重启 | 检测到新版本时 |

安装器是程序文件夹的交付载体，不是日常运行入口。安装完成后，安装器可以删除。

当前安装器采用按用户安装，不需要管理员权限，便于 `updater.exe` 原子替换程序组件；用户配置、日志、缓存和下载模型存放在 `%LOCALAPPDATA%\LocalHighlightStudio\`，与程序安装目录分离。

## 4. 组件边界

推荐将发布内容划分为四个独立组件：

| 组件 | 内容 | 更新策略 |
|---|---|---|
| Desktop | PyQt、REST/WebSocket 客户端、界面资源 | 修改 UI 时单独更新 |
| Sidecar | FastAPI、队列、媒体处理、本地 AI 推理依赖 | 修改后端或 AI 流程时单独更新 |
| FFmpeg | `ffmpeg.exe`、`ffprobe.exe` | 版本变化时整体更新 |
| Models | SenseVoice、CLIP、YOLO | 按模型和版本独立更新 |

架构边界必须保持：

- 桌面端只负责 UI、配置管理以及通过 REST/WebSocket 调用后端；
- Torch、OpenCV、FunASR、ModelScope、Ultralytics、CLIP、ChromaDB 等依赖只允许进入 sidecar；
- 模型文件不嵌入桌面端或 sidecar；
- FFmpeg 作为发布级公共组件，只保留一份；
- 用户配置和运行数据不与程序二进制混合更新。

## 5. 体积优化方案

### 5.1 分离桌面端和后端构建环境

桌面端和 sidecar 必须使用独立虚拟环境。

桌面端构建环境只安装：

```text
PyQt6
requests
websocket-client
python-dotenv
pyinstaller
```

sidecar 构建环境安装 `backend/requirements.txt` 中的依赖。

这样可以避免 PyInstaller 从同一个环境中错误收集 Torch、OpenCV 和 AI 框架到桌面端。

### 5.2 限制桌面端依赖收集

在 `desktop/localhighlightstudio.spec` 中明确排除后端依赖，例如：

```python
excludes = [
    "torch",
    "torchvision",
    "torchaudio",
    "cv2",
    "numpy",
    "scipy",
    "onnxruntime",
    "ultralytics",
    "funasr",
    "modelscope",
    "open_clip",
    "chromadb",
    "langgraph",
    "llvmlite",
]
```

构建后需要增加自动检查：只要桌面端 `_internal/` 中再次出现上述包，构建就直接失败。

### 5.3 清理 sidecar 重复依赖

重点检查以下重复文件：

- `torch_cpu.dll`；
- `torch_python.dll`；
- NumPy/OpenBLAS；
- SciPy/OpenBLAS；
- ONNX Runtime；
- OpenCV 自带的 FFmpeg DLL。

应优先通过 PyInstaller hook 和 spec 文件控制二进制收集，而不是构建完成后盲目删除。每次调整后必须运行后端健康检查和一次真实推理流程。

### 5.4 模型独立发布

模型组件建议拆分为：

```text
LocalHighlightStudio-Models-SenseVoice-1.0.0.zip
LocalHighlightStudio-Models-CLIP-1.0.0.zip
LocalHighlightStudio-Models-YOLO-1.0.0.zip
```

发布时提供两个渠道：

- 标准版：安装核心程序，缺少的模型由模型中心按需下载；
- 离线版：安装包或离线资源包中包含完整模型。

模型更新时只替换发生变化的模型，不重新下载整个程序。

### 5.5 预期体积

第一轮消除桌面端重复依赖后，完整目录预计可以从约 2.9 GB 降至约 1.5～1.8 GB。模型改为按需下载后，核心安装包预计可进一步降低到约 500～800 MB。最终体积以依赖清理和真实运行验证结果为准。

## 6. 构建速度优化方案

安装器本身不会明显加速 PyInstaller。真正的提速来源是组件化构建和缓存复用。

当前构建脚本会清理全部中间产物，并同时重新构建 desktop 和 sidecar。建议扩展为：

```powershell
python tools\build_release.py clean
python tools\build_release.py build-desktop
python tools\build_release.py build-sidecar
python tools\build_release.py assemble
python tools\build_release.py verify
python tools\build_release.py installer --channel standard
python tools\build_release.py installer --channel offline
```

也可以提供简化入口：

```powershell
python tools\build_release.py --component desktop
python tools\build_release.py --component sidecar
python tools\build_release.py --component all
```

推荐的中间目录：

```text
build/
├─ desktop_dist/
├─ sidecar_dist/
├─ staging/
├─ cache/
├─ reports/
└─ logs/
```

增量构建规则：

| 修改内容 | Desktop | Sidecar | Models | FFmpeg | 安装器 |
|---|---:|---:|---:|---:|---:|
| UI/桌面逻辑 | 重建 | 复用 | 复用 | 复用 | 可重建 |
| 后端/API/AI 逻辑 | 复用 | 重建 | 复用 | 复用 | 可重建 |
| 模型版本 | 复用 | 视兼容性决定 | 更新对应模型 | 复用 | 离线版重建 |
| FFmpeg 版本 | 复用 | 复用 | 复用 | 更新 | 重建 |
| 文档或非运行资源 | 通常复用 | 通常复用 | 复用 | 复用 | 按需重建 |

首次完整构建仍然需要较长时间，但日常只修改某个组件时，不再重复构建全部内容。

## 7. 版本与差异化更新

### 7.1 组件级版本

建议同时维护产品版本和组件版本：

```json
{
  "product_version": "1.1.0",
  "components": {
    "desktop": "1.1.0",
    "sidecar": "1.0.3",
    "ffmpeg": "8.1.0",
    "sensevoice": "1.0.0",
    "clip": "1.0.0",
    "yolo": "8.3.0"
  }
}
```

桌面端与 sidecar 的 API/协议版本必须保持兼容。协议不兼容时，更新器应强制同时更新这两个组件。

### 7.2 发布清单

`manifest.json` 应记录：

- 产品版本；
- 构建编号和构建时间；
- Windows 架构；
- 每个组件的版本、下载地址、文件大小和 SHA256；
- Desktop 与 Sidecar 的协议版本；
- 最低可直接升级版本；
- 是否必须完整安装；
- 更新说明。

示例：

```json
{
  "format": 2,
  "product_version": "1.1.0",
  "build_number": 15,
  "protocol_version": 2,
  "components": {
    "desktop": {
      "version": "1.1.0",
      "url": "desktop-1.1.0.zip",
      "bytes": 150000000,
      "sha256": "..."
    },
    "sidecar": {
      "version": "1.0.3",
      "url": "sidecar-1.0.3.zip",
      "bytes": 620000000,
      "sha256": "..."
    }
  }
}
```

### 7.3 推荐的更新粒度

第一阶段采用“组件级差异更新”：

```text
desktop-1.0.0-to-1.0.1.zip
sidecar-1.0.2-to-1.0.3.zip
model-clip-1.0.0.zip
```

它不是逐字节补丁，而是只下载发生变化的组件。这种方式实现简单、稳定，也能避免重复下载大型模型。

第二阶段可对 Desktop 和 Sidecar 引入逐文件或二进制差分补丁。模型、Torch 大型 DLL 和 FFmpeg 更适合按文件或组件整体替换，因为二进制差分收益不稳定，复杂度和失败风险更高。

### 7.4 更新流程

应用内更新流程

```text
主程序检查远程 manifest
          ↓
比较本地组件版本和 SHA256
          ↓
软件保持运行，后台下载差异包并显示进度
          ↓
校验大小、SHA256 和签名
          ↓
用户确认重启安装，启动 updater.exe
          ↓
更新器核实当前版本、更新文件和安装目录的写入权限
          ↓
主程序保存设置、停止自己的 sidecar，确认安装后退出
          ↓
备份旧版本并原子替换
          ↓
校验已替换的文件并写入版本清单
          ↓
成功：删除备份并重启
失败：恢复备份，重新打开原版本并报告错误
```

下载、校验或安装准备失败时，主窗口保持运行。选择稍后安装可复用通过校验的缓存。更新器等待原进程退出后再写入安装目录，安装错误记录在用户数据目录的 `logs/updater-error.log`。

应用内重启确认需要更新器 1.0.4 或更高版本。更新器通过离线一键升级包或完整安装器替换。Desktop、Sidecar、FFmpeg 和 Models 仍可通过应用内组件更新包交付。

### 7.5 用户配置和数据

以下内容不应存放在程序安装目录或被更新包直接覆盖：

- API Key；
- 用户配置；
- 下载的模型状态；
- 日志；
- 本地数据库；
- 任务历史；
- 临时视频和输出文件。

建议统一存放到：

```text
%LOCALAPPDATA%\LocalHighlightStudio\
├─ config/
├─ models/
├─ data/
├─ logs/
├─ cache/
└─ updates/
```

安装、升级和卸载程序时，默认保留用户数据；完全卸载时再由用户选择是否删除。

## 8. 安装器方案

当前阶段推荐使用 Inno Setup 生成 Windows 安装器，后续如需企业集中部署、Microsoft Store 或更严格的系统集成，再评估 MSIX。

安装器应完成：

- 检查受支持的 Windows 版本和 CPU 架构；
- 安装程序目录；
- 创建桌面和开始菜单快捷方式；
- 注册“应用和功能”卸载项；
- 设置主程序和卸载程序图标；
- 处理覆盖安装和版本升级；
- 保留用户配置与模型；
- 安装完成后可选启动主程序。

正式发布命名建议：

```text
LocalHighlightStudio-Setup-1.0.0-windows-x64.exe
LocalHighlightStudio-Offline-Setup-1.0.0-windows-x64.exe
LocalHighlightStudio-Portable-1.0.0-windows-x64.zip
```

## 9. 图标定制

### 9.1 图标资源

建议增加：

```text
desktop/assets/icons/LocalHighlightStudio.ico
desktop/assets/icons/LocalHighlightStudio-Setup.ico
desktop/assets/icons/LocalHighlightStudio-Updater.ico
```

三套图标分别用于主程序、安装器和更新器。ICO 文件同时包含：

```text
16×16
24×24
32×32
48×48
64×64
128×128
256×256
```

### 9.2 主程序 EXE 图标

在 `desktop/localhighlightstudio.spec` 的 `EXE(...)` 中配置：

```python
icon=str(DESKTOP_DIR / "assets" / "icons" / "LocalHighlightStudio.ico"),
```

### 9.3 PyQt 窗口和任务栏图标

在桌面入口初始化 `QApplication` 后设置：

```python
from PyQt6.QtGui import QIcon

app.setWindowIcon(QIcon(str(icon_path)))
```

同时将 `desktop/assets` 加入 PyInstaller 的 `datas`，确保冻结运行时可以访问图标资源。

### 9.4 安装器和快捷方式图标

安装器还应单独配置：

- 安装器 EXE 图标；
- 桌面快捷方式图标；
- 开始菜单图标；
- Windows“应用和功能”图标；
- 卸载程序图标。

主程序、安装器和快捷方式可以使用同一套品牌图标，也可以为安装器增加轻微的安装标识，但应保持整体视觉一致。

## 10. 安全要求

正式发布包原则上禁止包含：

- 未经显式发布配置允许的 `.env`；
- `DEEPSEEK_API_KEY` 等真实密钥；
- `LICENSE_DEV_SKIP`、`API_KEY_DEV_SKIP` 等开发绕过配置；
- 构建日志；
- 测试文件；
- 本地数据库；
- 模型缓存副本；
- 源码和调试产物。

当前版本为兼容 DeepSeek 调用，临时保留发布目录中的 `.env`。构建脚本通过 `packaging/release.json` 的 `bundle_env_file` 开关复制该文件，并将它作为 `runtime_env` 组件写入 manifest。后续完成用户密钥配置和安全存储后，应关闭该开关并移除发布包中的 `.env`。

构建脚本应增加敏感文件扫描，一旦发现上述内容就终止发布。API Key 应由用户在应用内填写，并存放到用户数据目录或 Windows 凭据存储中。

如果真实密钥曾经进入对外发布包，应立即撤销并轮换。

## 11. 构建后验收

每次发布至少执行以下检查。

### 11.1 静态检查

- 主程序、sidecar、FFmpeg 和 manifest 存在；
- 标准版和离线版的模型目录符合渠道定义；
- `.env` 是否存在必须与 manifest 中的 `bundled_env` 标记一致；
- Desktop 中不存在后端 AI 依赖；
- 所有 manifest 文件大小和 SHA256 正确；
- 桌面端与 sidecar 协议版本兼容；
- 组件体积没有异常增长。

### 11.2 运行检查

- `LocalHighlightStudio.exe` 能正常启动；
- 窗口、任务栏和快捷方式图标正确；
- sidecar 能被自动拉起；
- `/health` 返回成功；
- REST 和 WebSocket 合同正常；
- 模型状态接口正常；
- FFmpeg 和 FFprobe 可执行；
- 至少一个短视频可以完成扫描、分析和剪辑输出；
- 退出桌面端后 sidecar 能正确停止。

### 11.3 更新检查

- 能发现新版本；
- 只下载变化的组件；
- 下载中断后可以续传或安全重试；
- SHA256 不一致时拒绝安装；
- 更新前能停止相关进程；
- 更新成功后可以重启；
- 模拟替换失败时可以恢复旧版本；
- 用户配置、模型和任务数据不会丢失。

## 12. 分阶段实施顺序

### P0：发布安全和依赖边界

1. 当前兼容阶段允许受 manifest 管理的 `.env`，后续迁移到用户密钥配置；
2. 轮换可能已经进入发布包的真实密钥；
3. 将 Desktop 和 Sidecar 拆成独立构建虚拟环境；
4. 清理 Desktop 中的 Torch、OpenCV 等后端依赖；
5. 增加敏感文件、依赖边界和产物体积检查。

### P1：组件化构建

1. 支持单独构建 Desktop 和 Sidecar；
2. 复用未变化的模型和 FFmpeg；
3. 扩展 `manifest.json`，记录组件版本、文件大小和 SHA256；
4. 增加构建后健康检查和发布报告；
5. 默认生成标准目录包和便携 ZIP。

### P2：安装器和组件更新

1. 使用 Inno Setup 生成标准版和离线版安装器；
2. 将用户配置、日志和模型迁移到 `%LOCALAPPDATA%`；
3. 实现独立 `updater.exe`；
4. 支持 Desktop、Sidecar、FFmpeg 和模型的组件级更新；
5. 实现失败回滚和强制完整升级机制。

### P3：正式发布体系

1. 增加代码签名和更新清单签名；
2. 建立 Beta、RC、Stable 发布通道；
3. 建立自动构建、测试、生成安装器和发布流水线；
4. 根据实际带宽和更新频率评估二进制差分补丁；
5. 评估 MSIX 或企业集中部署能力。

## 13. 最终结论

LocalHighlightStudio 推荐采用以下长期方案：

```text
首次交付：一个安装器 EXE
安装结果：一个组件化程序目录
日常启动：LocalHighlightStudio.exe
本地后端：独立 sidecar
模型交付：标准版按需下载，离线版完整携带
版本更新：优先组件级差异更新
失败处理：独立 updater 原子替换并支持回滚
品牌图标：主程序、窗口、任务栏、快捷方式和安装器统一配置
```

该方案既能保持用户侧“下载一个安装包即可使用”的体验，又能避免真正单文件程序带来的启动慢、更新成本高和维护困难问题。

## 14. 当前实施状态与命令

本方案的打包逻辑已经落到以下位置：

- `tools/build_release.py`：组件构建、组装、验证、发布、ZIP、更新包和安装器入口；
- `tools/release_common.py`：SHA256、版本化 manifest 和安全解压；
- `tools/updater.py`：独立更新器、版本预检、原子替换和失败回滚；
- `packaging/release.json`：产品版本、协议版本、组件版本和体积阈值；
- `packaging/LocalHighlightStudio.iss`：Inno Setup 安装器；
- `packaging/*.spec`：Updater 的 PyInstaller 配置；
- `desktop/core/runtime_paths.py`：用户配置、模型、缓存和日志目录；
- `desktop/core/update_manager.py`：远程更新清单、下载和更新器启动逻辑；
- `tests/test_packaging_logic.py`：不执行真实打包的发布逻辑测试。

首次准备三个隔离构建环境：

```powershell
python tools\build_release.py prepare-envs
```

按组件构建：

```powershell
python tools\build_release.py build-desktop
python tools\build_release.py build-sidecar
python tools\build_release.py build-updater
```

组装和验证标准版：

```powershell
python tools\build_release.py assemble --channel standard
python tools\build_release.py verify --channel standard
```

组装和验证完整离线版：

```powershell
python tools\build_release.py assemble --channel offline
python tools\build_release.py verify --channel offline
```

生成组件更新包：

```powershell
python tools\build_release.py update-package --channel standard --component desktop
python tools\build_release.py update-package --channel standard --component sidecar
```

如需根据旧版 manifest 自动列出应删除的过期文件：

```powershell
python tools\build_release.py update-package `
  --channel standard `
  --component desktop `
  --base-manifest path\to\old\manifest.json
```

生成安装器：

```powershell
python tools\build_release.py installer --channel standard
python tools\build_release.py installer --channel offline
```

不带子命令时仍执行完整离线目录构建；默认不使用 `--clean`，从而复用 PyInstaller 缓存：

```powershell
python tools\build_release.py
```

需要彻底重建时显式传入：

```powershell
python tools\build_release.py --clean-build
```

三套图标资源已经接入。主程序使用 `LocalHighlightStudio.ico`，安装器使用 `LocalHighlightStudio-Setup.ico`，更新器使用 `LocalHighlightStudio-Updater.ico`；缺少对应图标时构建会直接报错，避免发布默认图标。

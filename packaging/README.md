# LocalHighlightStudio Windows 打包脚本

三种交付模式都有独立的一键脚本。脚本可以从任意工作目录调用，默认会构建
Desktop、Sidecar 和 Updater，组装离线资源，执行发布校验后再生成目标产物。

## 一键入口

### 一次生成全部离线交付格式

```powershell
.\tools\package_all_formats.ps1
```

该入口只构建一次 Desktop、Sidecar 和 Updater，随后复用组件输出，依次
生成完整发布目录、便携 ZIP 和离线安装器。迁移 Python 或构建机后使用：

```powershell
.\tools\package_all_formats.ps1 -CleanBuild -RefreshEnvironments `
  -PythonExecutable C:\path\to\python.exe
```

刷新环境时，构建器会检查已有 `.build_envs` 是否仍绑定当前构建 Python；
若环境已失效、Python 版本不一致或仍指向旧解释器，会自动删除并重建对应
的隔离构建环境。

### 完整发布目录

```powershell
.\tools\package_release_directory.ps1
```

默认输出：`dist\LocalHighlightStudio\`

该目录包含主程序、Sidecar、Updater、FFmpeg、完整模型和组件 manifest。

### 便携版 ZIP

```powershell
.\tools\package_portable_zip.ps1
```

默认输出：
`dist\LocalHighlightStudio-offline-<version>-windows-x64.zip`

ZIP 会先生成到临时文件，完成完整性检查后再替换正式产物，并自动更新
`dist\SHA256SUMS.txt`。

### 离线安装器

```powershell
.\tools\package_offline_installer.ps1
```

默认输出：
`dist\LocalHighlightStudio-offline-Setup-<version>-windows-x64.exe`

安装器先生成到 `build\installer\offline\`，成功后再发布到 `dist\`，并自动
更新 `dist\SHA256SUMS.txt`。该模式需要安装 Inno Setup 6，或通过
`INNO_SETUP_COMPILER` 指定 `ISCC.exe`。

离线包使用 `release.json` 固定的 Whisper Turbo INT8 权重。首次构建从指定的
Hugging Face 修订下载，并逐文件验证字节数和 SHA256。预下载的文件可通过
`LHS_WHISPER_TURBO_INT8_DIR` 提供，其他模型继续使用现有来源。

离线安装包从 `release.json` 固定的 NVIDIA cuBLAS wheel 取两个 CUDA 12 DLL 和
许可证，放在 `sidecar\cuda` 内。离线构建可通过 `LHS_NVIDIA_CUBLAS_WHEEL`
提供已经下载的原 wheel。程序优先用随包 cuBLAS 和系统 NVIDIA 驱动转写，GPU
不可用时使用 CPU。同样支持显式 `LHS_CUDA_RUNTIME_DIR`、系统 `PATH`、`CUDA_PATH`
和已注册 CPython 环境里的 NVIDIA 动态库。FFmpeg 的 NVENC 独立于转写运行库。

AMD 视频编码使用随包 FFmpeg 的 AMF。程序按显卡选择 NVENC 或 AMF，硬件编码失败时重试 x264。混合显卡机器先尝试 NVIDIA，再尝试 AMD。
AMD Whisper 复用主包的 Turbo INT8 权重，ROCm 和独立的 CTranslate2 HIP 构建放在用户目录。精简离线安装器维持 1.1.4 的字节上限。

全离线合一安装器内置 NVIDIA 和 AMD 转写组件，Windows 安装完成后自动选择可用显卡。使用与 `release.json` 中 `amd_asr_archive` 字节数及 SHA-256 一致的组件 ZIP 生成合一安装器。

```powershell
python tools/build_release.py installer --channel offline --amd-asr-archive "dist/LocalHighlightStudio-1.1.5-AMD-ASR-ROCm-7.2-windows-x64.zip"
```

输出为 `dist\LocalHighlightStudio-offline-universal-Setup-<version>-windows-x64.exe`。安装器将 AMD 组件放入 `%LOCALAPPDATA%\LocalHighlightStudio\amd-asr`。

在兼容 ROCm 7.2 的 AMD 验收机上，可运行以下命令准备当前用户的 AMD 运行库。该命令校验上游固定文件并提取运行时组件，首次下载约 1.23 GiB。程序启动时自动发现这个组件，无需修改系统 PATH。

```powershell
python tools/prepare_amd_asr.py
```

准备到验收目录时使用 `--output`，并用 `LHS_ASR_ROCM_DIR` 指向该目录以隔离测试。音频转写日志的 `gpu_backend=rocm` 和成片日志的 `encoder=h264_amf` 分别表示 AMD 推理和编码已实际完成。准备正式发布前，应在 Radeon 实机复验这两项以及 CPU 回退。

## 通用参数

| 参数 | 用途 |
|---|---|
| `-ReuseComponents` | 跳过 PyInstaller，复用现有 Desktop、Sidecar、Updater 构建结果 |
| `-CleanBuild` | 重建组件时向 PyInstaller 传入 `--clean` |
| `-RefreshEnvironments` | 重新安装三个隔离构建环境的依赖并刷新依赖锁定报告 |
| `-PythonExecutable <path>` | 指定用于运行总构建器的 Python |
| `-DryRun` | 只显示将要执行的命令，不修改产物 |
| `-Channel standard` | 仅目录和 ZIP 支持；生成不包含模型的标准渠道产物 |

首次运行时，如果 `.build_envs` 中缺少某个组件环境，脚本会自动准备对应环境。
依赖文件发生变化后应使用 `-RefreshEnvironments`。`-ReuseComponents` 只适合
源码和构建依赖没有变化、仅需重新生成交付格式的情况。

常用快速命令：

```powershell
# 组件没有变化，只重新生成 ZIP
.\tools\package_portable_zip.ps1 -ReuseComponents

# 彻底重建并生成安装器
.\tools\package_offline_installer.ps1 -CleanBuild -RefreshEnvironments

# 查看完整目录模式的执行计划
.\tools\package_release_directory.ps1 -DryRun
```

如果系统执行策略阻止直接运行 `.ps1`，可以使用：

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\package_offline_installer.ps1
```

## 共享流程

三个入口都复用 `tools\package_common.ps1`，核心打包能力仍集中在
`tools\build_release.py`：

1. 自动检查或准备隔离构建环境；
2. 按需构建 Desktop、Sidecar、Updater；
3. 组装 `standard` 或 `offline` staging；
4. 校验文件完整性、组件边界、体积上限和 manifest SHA256；
5. 发布完整目录、便携 ZIP 或 Inno Setup 安装器；
6. ZIP 和安装器自动维护 `SHA256SUMS.txt`。

脚本会持有 `build\package.lock`，避免两个打包流程同时修改共享 staging。
完整目录和 ZIP 使用临时产物完成校验后再发布，以保留上一份可用产物。

## 版本与安全

发布前先修改 `packaging\release.json` 中的产品版本和组件版本。当前
`bundle_env_file` 为 `false`。离线安装包使用本地模型运行。需要启用可选的
DeepSeek 重排时，可在运行环境设置 `DEEPSEEK_API_KEY`，也可沿用本机的配置。

正式对外发布仍应配置 Windows 代码签名。未签名安装器和 EXE 可能触发
SmartScreen 提示。

## 文件级增量更新

使用旧版发布目录原始的 `manifest.json` 作为基线。构建器逐文件比较 SHA-256，差异 ZIP 只包含新增或修改的文件，并列出需要删除的文件。本地更新器核对组件版本和复用文件，校验 ZIP 后，备份并替换受影响的文件。更新失败时恢复备份。模型、FFmpeg 和运行库的文件只在内容变化时进入增量包。

已安装的 1.1.6 需要先应用一次启动更新包。用户退出软件，解压 ZIP 并双击 `LocalHighlightStudio-Update.exe`。启动包同样使用文件级增量，可替换旧版更新器。

```powershell
python tools\build_release.py build-update-launcher
python tools\build_release.py update-bundle --channel offline `
  --base-manifest D:\releases\1.1.6\manifest.json
```

### GitHub 发布与应用内更新

用 Windows x64 自托管 runner 运行 `Publish incremental Windows update`。将 `lhs-release` 标签加到已准备好 Python、GitHub CLI、项目测试依赖、`.build_envs` 和离线构建素材的 runner。保留每次正式发布的干净 `manifest.json`，并用 runner 环境变量 `LHS_RELEASE_BASE_MANIFEST` 指向本次支持的基线。常规发布复用启动版本中已发布的 `updater.exe`，组件有变化时更新 `packaging/release.json` 的相应版本。

在工作流的 `windows-release` 环境配置以下值。

| 类型 | 名称 | 值 |
| --- | --- | --- |
| Variable | `LHS_PUBLIC_RELEASE_REPO` | 可选的公开分发仓库，默认使用当前仓库 |
| Variable | `LHS_RELEASE_UPDATE_PUBLIC_KEY` | 可选的 Ed25519 公钥覆盖值，默认读取 `packaging/release.json` |
| Secret | `LHS_PUBLIC_RELEASE_TOKEN` | 使用独立分发仓库时配置，可向该仓库发布 Release |
| Secret | `LHS_RELEASE_UPDATE_PRIVATE_KEY` | 与公钥对应的 Ed25519 原始私钥，64 位十六进制 |

第一次发布时勾选 `bootstrap`。它发布启动增量和签名清单，同时构建带公钥与更新地址的 Desktop。后续发布保持 `bootstrap` 关闭，只上传差异包和签名清单。当前已安装最新版本时，“帮助 → 检查更新”会显示已是最新版本。新版本发布后，客户端会校验签名、下载适用的差异包并校验 SHA-256，待当前剪辑任务结束后可应用更新并重启。设置 runner 的 `LHS_RELEASE_BASE_MANIFEST_DIR` 可同时支持多个旧版本，将各旧版的发布 manifest 以不同文件名存入该目录。只有装过支持应用内更新的启动版的基线才应加入这个目录。

发布后保留 Release 文件名、基线及构建记录。更新公钥或运行中的 `updater.exe` 需要另外发布启动包。GitHub Actions 不上传全量安装器，单个增量附件必须小于 2 GiB。

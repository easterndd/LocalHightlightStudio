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

该目录包含主程序、Sidecar、Updater、FFmpeg、完整模型、组件 manifest，以及
当前兼容阶段要求携带的 `.env`。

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
`bundle_env_file` 为 `true`，因此 `.env` 会作为 `runtime_env` 组件打包；完成
用户级 DeepSeek 密钥存储后，应关闭该开关并轮换曾经发布过的真实密钥。

正式对外发布仍应配置 Windows 代码签名。未签名安装器和 EXE 可能触发
SmartScreen 提示。

## 组件差异更新

当前产品版本为 `1.0.1`。组件更新按照正常版本序列执行，例如
`1.0.0 → 1.0.1`。生成更新包时必须使用对应旧版本安装目录里的
`manifest.json` 作为 `--base-manifest`，来源组件版本必须精确匹配。

只实现或测试更新逻辑时不要执行以下命令；正式发布时再运行：

```powershell
python tools\build_release.py build-update-launcher --clean-build
python tools\build_release.py update-bundle --channel standard --component all `
  --base-manifest D:\path\to\installed-1.0.0-manifest.json
```

`update-bundle` 会在被明确调用时生成一个面向用户的 ZIP，内部包含一键更新
程序、bundle 描述文件及 Desktop/Sidecar/updater 组件包。用户只需退出软件、解压 ZIP
并双击 `LocalHighlightStudio-Update.exe`；不需要卸载、选择安装目录或手动复制
组件。新版桌面端同时提供“帮助 → 检查更新”，远程地址来自发布 manifest 的
`update_feed_url` 或环境变量 `LOCALHIGHLIGHTSTUDIO_UPDATE_FEED_URL`。

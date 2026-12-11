# NVIDIA 转写兼容与验收

候选版本 1.1.10 使用现有 Whisper Turbo 模型和 CTranslate2 4.9.2，
随包 cuBLAS 更新到 12.8.5.5。构建器按发布清单的长度与 SHA-256
验证 wheel，只提取两份推理 DLL 和许可证。

NVIDIA 转写首先尝试默认 INT8/FP16。遇到不支持的计算类型、
cuBLAS 不支持或原生进程异常退出时，以独立进程尝试 FP16。
超时或显存不足时按剩余时间回退 CPU。同一任务缓存确定失败的精度，
有有效字幕的成功精度用于后续集数。新任务重新探测。

任务日志的 `asr_worker_done` 包含实际设备、精度、CTranslate2 版本、
显卡名称、计算能力、CUDA 驱动 API 版本，以及已加载 DLL 的真实路径
和 Windows 文件版本。`asr_gpu_attempt_failed` 保留失败精度和诊断信息。
CUDA 驱动 API 版本与 cuBLAS 发布版本是不同字段。

使用一段有清晰对白的原片进行实际计算自检。

```powershell
& ".\sidecar\ai-clipper-sidecar.exe" --asr-self-test "D:\素材\第1集.mp4" --report "D:\验收\asr-gpu.json"
```

自检提取前 30 秒音频并使用日常任务的隔离转写路径。
报告 `passed=true` 必须同时满足实际 GPU 转写与有效字幕。
CPU 回退或无对白返回退出码 3，执行异常返回退出码 2。
可用 `--language en` 等参数指定原片语言。

发布验收需要分别在 RTX 2060 和 RTX 5060 上执行。
本机 2060 的测试结果只能证明 2060 的运行情况。
模型、视频编码器和运行库各自核验，转写报告中的 `gpu_backend=cuda`
用于证明 Whisper 实际使用显卡。

增量发布须使用新产品与后端组件版本，并对旧版原始发布 manifest 生成文件差异。
此次 GPU 库变更会包含 `sidecar/cuda/bin` 的两份 DLL。
构建验证中后端体积上限相应调整为 2000 MiB，模型组件从旧安装复用。

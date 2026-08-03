# 双项目融合：本地 AI 高光剪辑与 AI 仿真人/漫剧生产平台 PRD

> 目标：将 `HighLightEditor` 的成熟桌面交互、水印模板、片尾模式、任务进度体验，与 `PyChramProject` 的本地 AI 识别、DeepSeek 精排、多集拼接和 FastAPI 后端能力融合，形成一个可长时间运行、交互简单、使用逻辑清晰、高效产出短剧高光的视频生产平台。当前重点扩展到真人短剧、AI 仿真人剧和 AI 漫剧。
>
> 本文是项目产品需求、技术架构、交付策略和后续开发路线的主 PRD。其他专项文档用于补充细节，不得与本文产生冲突。

> **实现状态基线：2026-07-17。** 本文后文的“已实现/部分实现/待开发”以当前仓库代码、测试和打包配置为准；早期章节中保留的迁移描述属于历史背景，不再代表当前目录结构。

## 0. 2026-07-17 当前实现摘要

| 领域 | 当前状态 | 事实依据 | 下一步 |
|---|---|---|---|
| 桌面端 | 已实现 | `desktop/` PyQt6、任务历史、进度、日志、结果总览、模型中心、激活和更新入口 | 结果审片和单片重渲染 |
| 后端 | 已实现 | `backend/app/` FastAPI、队列、SQLite、WebSocket、LangGraph、本地模型和媒体服务 | checkpoint/resume、资源治理 |
| 双项目融合 | 主链路已完成 | Coze 已退出主流程，桌面端通过 REST/WebSocket 调用 FastAPI | 清理历史描述和兼容代码 |
| 任务契约 | 基本完成 | 任务快照、精确输出数量、`partial`、manifest、job summary、clip 级失败 | 统一事件 code/detail/action |
| 片尾/水印/分辨率 | 已实现并有契约测试 | 四种片尾模式、模板校验、字体发现、输出分辨率、后处理状态 | 真实 FFmpeg E2E fixture |
| 文件名/最终码率 | 已实现 | 用户标识、Windows 清洗、最终码率快照、CPU/NVENC、FFprobe ±10% 验收 | 继续完善平台输出模板 |
| 模型中心 | 基础能力已实现 | `model_catalog.json`、状态检查、断点下载、SenseVoice 多文件检查、sidecar 下载代理 | 安全解压、签名、生产下载源、用户目录优先级 |
| 打包 | 组件化已实现 | 独立 desktop/sidecar/updater 构建、目录包、ZIP、安装器、manifest、SHA256 | 干净机器真实 E2E、缩减重复依赖 |
| 更新 | 核心链路已实现 | `update_manager.py`、updater、组件包、回滚校验、更新 feed 解析 | 配置生产 feed、签名、灰度渠道 |
| AI 仿真人/漫剧 | 架构预留，专用算法未完成 | 现有 ASR、YOLO/CLIP、音频和评分可运行，但无正式角色/画风/口型指标 | 先做质量报告，再接入评分 |

当前产品应被定义为：**短剧本地 AI 高光生产工具 v1.0.x，正在从“可运行闭环”进入“稳定生产和 AI 漫剧适配”阶段。**

## 1. 结论先行

建议新项目采用下面的组合策略：

- 前端主体验：以 `HighLightEditor` 的 PyQt6 桌面端为基础。
- 后端 AI 能力：迁入 `PyChramProject` 的 FastAPI + 队列 + LangGraph + 本地模型流水线。
- 高光时间轴来源：废弃 Coze 工作流主链路，改为本地识别生成候选时间轴，再由 DeepSeek 精排。
- 水印/片尾/输出体验：保留并升级 `HighLightEditor` 的水印模板、片尾模式、输出分辨率、恢复处理和任务历史。
- 未来视觉 API：设计为可选补充识别插件，不参与 MVP 强依赖。

一句话架构：

```text
PyQt6 简洁桌面前端
    ↓ REST / WebSocket
FastAPI 本地后端服务
    ↓
多集拼接 → 本地 ASR/视觉/音频分析 → 候选高光 → DeepSeek 精排 → 水印/片尾渲染 → 输出
```

## 2. 两个项目优缺点对比

### 2.1 HighLightEditor

优势：

- PyQt6 桌面端成熟，已有主窗口、参数面板、任务历史、统计、日志、进度、暂停/继续。
- 水印系统强：模板化水印、文本层、图片层、横竖屏模板、画布缓存、字体发现、透明 PNG canvas 叠加。
- 片尾逻辑细：支持原集片尾、外部片尾、正文到原集末尾等多种输出结构。
- 长时间任务体验好：子进程隔离、结构化 `[PIPELINE_EVENT]`、恢复检查点、失败边界。
- 输出分辨率规则清楚：source、360p、540p、720p、1080p、自定义 9:16。
- 测试覆盖较多，尤其水印、模糊、时间轴、片尾、管线事件。

劣势：

- 核心高光时间轴依赖 Coze 工作流，网络、上传、工作流稳定性会直接影响主流程。
- 视频上传成本高，大任务等待时间长，超时和重试复杂。
- 时间轴质量受远端 prompt 和 Coze 响应结构影响，本地可控性弱。
- 处理管线和 UI 之间仍有部分“日志文本解析”耦合，虽然已有结构化事件但历史逻辑残留多。
- 配置中仍有 API Key、服务 URL、远端任务 API、更新服务等历史包袱。
- 部分旧文档、旧副本和 Coze 相关计划文件较多，后续维护容易分散注意力。

### 2.2 PyChramProject

优势：

- 本地模型链完整：SenseVoice ASR、YOLO、CLIP、音频峰值、场景检测。
- FastAPI 后端清晰：REST、WebSocket、SQLite、任务队列、配置、许可证。
- LangGraph 流水线结构明确，阶段可观测性好。
- 多集拼接优先架构适合短剧批量处理：先拼接前 N 集，再统一分析。
- DeepSeek 精排已有完整回退逻辑：无 Key 或失败时可规则排序。
- 本地 ChromaDB 存储 ASR、视觉帧、高光候选特征，后续扩展检索和复盘方便。
- 模型惰性加载，长视频根据时长自动降级采样，能控制内存压力。

劣势：

- 前端源码已编译，UI 可维护性弱；现有 Electron 注入配置面板不适合作为长期主前端。
- 水印/贴纸能力有，但没有 HighLightEditor 的模板编辑器和模板资产管理成熟。
- 片尾模式不如 HighLightEditor 细，更多偏向统一片头/片尾轮询。
- 高光选择逻辑仍需结合业务重新调参，比如输出 60 条、不同长度档位、首集覆盖等。
- 部分源码注释和历史备份文件存在编码/残留问题，需要清理。

## 3. 新项目定位

项目名称建议：

```text
LocalHighlightStudio
```

产品定位：

```text
面向短剧批量剪辑的本地 AI 高光产出工具。
用户选择剧集文件夹，配置输出数量、时长档位、水印模板和片尾模式后，系统在本地完成识别、评分、精排、渲染和输出。
```

核心目标：

- 不依赖 Coze 主链路。
- 本地可长时间稳定运行。
- UI 只暴露必要配置，避免复杂 AI 参数打扰用户。
- 失败可恢复，单剧失败不阻断全局批次。
- 输出视频命名、目录、manifest、日志都可追踪。
- 后期可接入视觉识别 API 作为增强项，而不是主流程依赖。

## 4. 推荐技术架构

### 4.1 进程架构

```mermaid
flowchart TB
    UI["PyQt6 Desktop UI"] --> CTRL["Frontend Controller"]
    CTRL --> API["Local FastAPI Backend"]
    API --> QUEUE["Job Queue"]
    QUEUE --> GRAPH["LangGraph AI Pipeline"]
    GRAPH --> LOCAL["Local Models"]
    GRAPH --> DS["DeepSeek API"]
    GRAPH --> RENDER["FFmpeg Render Engine"]
    RENDER --> WM["Watermark / Ending Engine"]
    API --> DB[("SQLite")]
    API --> VDB[("ChromaDB")]
    API --> WS["WebSocket Progress"]
    WS --> UI
```

### 4.2 模块边界

前端：

- 使用 `HighLightEditor/front_project` 作为主 UI。
- `PipelineController` 不再启动 `highlight_pipeline_merged.py` 子进程作为主链路。
- 新增 `LocalBackendController`：启动/检测本地 FastAPI 后端。
- 新增 `ApiJobController`：通过 REST 创建任务，通过 WebSocket 监听进度。
- 保留任务历史、统计、日志、配置面板、水印模板编辑器。

后端：

- 使用 `PyChramProject/backend/app` 作为本地后端基座。
- 保留 FastAPI、SQLite、队列、WebSocket、LangGraph。
- 引入 HighLightEditor 的水印模板和片尾模块。
- 输出阶段由新的 `render_service` 统一调度：高光片段渲染、水印、片尾、分辨率归一化。

媒体层：

- `PyChramProject` 负责：拼接、场景检测、ASR、视觉、音频、评分、DeepSeek 精排。
- `HighLightEditor` 负责：模板水印、片尾结构、输出分辨率、恢复检查点思路。

## 5. 目标使用流程

用户侧流程必须压到 5 步以内：

1. 选择短剧根目录。
2. 选择输出目录和水印模板。
3. 设置输出数量、时长档位、处理集数。
4. 点击开始。
5. 等待完成，打开输出目录。

高级选项默认折叠：

- DeepSeek API Key。
- 是否启用 YOLO/CLIP/SenseVoice。
- GPU/CPU 编码策略。
- 片尾模式。
- 首集覆盖数量。
- 视觉 API 补充识别开关。

## 6. 新高光逻辑设计

### 6.1 识别主链路

```mermaid
flowchart TD
    A["扫描剧集目录"] --> B["按集号排序"]
    B --> C["拼接指定集范围"]
    C --> D["场景检测"]
    D --> E["并行本地识别"]
    E --> E1["SenseVoice ASR"]
    E --> E2["YOLO/CLIP 视觉"]
    E --> E3["音频峰值"]
    E1 --> F["候选片段评分"]
    E2 --> F
    E3 --> F
    F --> G["候选扩展与去重"]
    G --> H["DeepSeek 精排"]
    H --> I["输出计划生成"]
    I --> J["水印/片尾/渲染"]
```

### 6.2 本地评分信号

保留 `PyChramProject` 的多信号评分：

- 视觉动作分：画面活跃度、YOLO 事件密度。
- 音频能量分：爆点、争吵、高潮音量。
- 对白关键词分：冲突、反转、悬念、情绪词。
- 目标检测分：人物/物体检测置信度。
- CLIP 语义分：与“精彩瞬间 / highlight moment”的相似度。
- 场景变化奖励：短场景和快节奏转场。

建议新增短剧业务信号：

- 首集钩子加权：前 1-2 集的强冲突片段给轻微加权。
- 剧情连续性分：候选片段覆盖的 ASR 密度、句子完整度。
- 结尾留钩分：结尾是否处于问题、反转、身份揭示前后。
- 重复故事线惩罚：ASR 文本相似、时间过近、同集过密时降权。

### 6.3 DeepSeek 精排角色

DeepSeek 只做：

- 候选排序。
- 片段标题。
- 钩子类型。
- 选择理由。
- 故事线去重判断。

DeepSeek 不做：

- 不上传完整视频。
- 不直接决定原始时间轴。
- 不替代本地模型识别。

输入给 DeepSeek 的数据结构建议：

```json
{
  "drama_name": "剧名",
  "synopsis": "简介",
  "target_count": 30,
  "duration_buckets": [
    {"bucket": "A", "min_sec": 120, "max_sec": 180, "count": 5},
    {"bucket": "B", "min_sec": 180, "max_sec": 480, "count": 15},
    {"bucket": "C", "min_sec": 480, "max_sec": 840, "count": 10}
  ],
  "candidates": [
    {
      "id": "c001",
      "start": 123.4,
      "end": 256.8,
      "episodes": [1, 2],
      "score": 82.5,
      "hook_type": "conflict",
      "asr_summary": "候选内对白摘要",
      "signals": {}
    }
  ]
}
```

### 6.4 视觉 API 预留位

后期视觉 API 不进入 MVP 主链路，设计成补充识别器：

```text
LocalVisionProvider
RemoteVisionProvider
NullVisionProvider
```

接口：

```python
class VisionProvider:
    async def analyze(
        self,
        video_path: Path,
        scenes: list[SceneSegment],
        context: VisionContext,
    ) -> list[VisionEvent]:
        ...
```

融合策略：

- 本地 YOLO/CLIP 结果永远先产出。
- API 成功时追加 `remote_labels`、`remote_summary`、`remote_score`。
- API 失败时只记录 warning，不影响最终产出。
- API 只上传抽帧或低码率短片段，不上传完整原始剧集，降低成本和隐私风险。

## 7. 水印逻辑融合方案

建议直接保留 `HighLightEditor` 水印模板体系，并改造成后端共享服务。

保留能力：

- `watermark_templates.json`
- 竖屏/横屏默认模板。
- 文本层：
  - 剧名：`《{drama_name}》`
  - 个人标识：如 `NM`
  - 提示语：`剧情纯属虚构 请勿模仿`
- 图片层：
  - 本地上传资产。
  - 透明度、位置、大小。
- 模板复制、编辑、删除、激活。
- 设计画布到真实视频分辨率的等比缩放。
- PNG canvas 缓存，避免每条视频重复渲染复杂水印。

迁移方式：

- 把 `HighLightEditor/back_project/watermark_template.py` 迁到新后端：

```text
backend/app/media/watermark_template.py
backend/app/media/watermark_renderer.py
```

- 把 `front_project/core/watermark_template_store.py` 保留在前端或改成共享 JSON schema。
- FastAPI 增加水印模板接口：

```text
GET    /api/watermark/templates
POST   /api/watermark/templates
PUT    /api/watermark/templates/{id}
DELETE /api/watermark/templates/{id}
POST   /api/watermark/assets
POST   /api/preview/watermark
```

渲染策略：

1. 后端根据输出视频实际分辨率选择 portrait/landscape 模板。
2. 模板渲染为透明 PNG canvas。
3. FFmpeg 将 canvas overlay 到视频。
4. 如果图片层失败，则回退 text-only canvas。
5. 如果模板失败，则回退默认三文本水印。
6. 如果水印整体失败，任务状态标记为 partial，不应静默成功。

## 8. 片尾和输出模式融合

建议保留 HighLightEditor 的四种模式，但默认使用更简单的模式 C：

| 模式 | 名称 | 是否外部片尾 | 是否原集片尾 | 适用场景 |
| --- | --- | --- | --- | --- |
| A | 高光正文 + 原集片尾 + 外部片尾 | 是 | 是 | 投流素材需要完整引导 |
| B | 高光正文 + 外部片尾 | 是 | 否 | 平台统一片尾 |
| C | 高光正文 + 原集片尾 | 否 | 是 | 保留原剧风格，默认推荐 |
| D | 仅高光正文 | 否 | 否 | 纯净素材或二次剪辑 |

与本地 AI 高光结合时：

- 本地 AI 生成的是正文候选起点/核心片段。
- 输出计划阶段决定最终 end：
  - B 模式：可使用候选推荐 end，并按时长档位校正。
  - A/C/D 模式：可扩展到对应集正文末端或安全句子边界。
- `episode_time_map` 是关键：它能把拼接长视频时间映射回原集。

建议新增 `TailService`：

```text
TailService
├── detect_source_tail_local()
├── generate_source_tail_assets()
├── map_highlight_to_source_episode()
└── compose_final_with_tail()
```

MVP 可以先不做复杂片尾模型识别：

- 先用固定尾部检测规则或用户配置“每集末尾 N 秒为片尾”。
- 后续再引入本地视觉/音频片尾识别，或视觉 API 补充识别。

## 9. 长时间运行与恢复设计

新项目必须采用“任务状态机 + 检查点”。

任务状态：

```text
pending → running → success
                  ↘ partial
                  ↘ failed
                  ↘ cancelled
```

单剧阶段检查点：

```json
{
  "state_version": 1,
  "job_id": "...",
  "task_id": "...",
  "drama_name": "...",
  "completed_stage": "llm_rank",
  "concat_video": "...",
  "episode_time_map": [],
  "scenes_path": "...",
  "asr_path": "...",
  "vision_path": "...",
  "audio_path": "...",
  "candidates_path": "...",
  "ranked_path": "...",
  "rendered_files": []
}
```

恢复规则：

- 文件存在且 schema 版本匹配才复用。
- 配置改变影响输出尺寸、水印模板、片尾模式时，从渲染阶段重跑。
- 模型开关改变时，从识别阶段重跑。
- 集数范围改变时，从拼接阶段重跑。

长时间运行策略：

- 单剧失败不停止整个批次。
- 每个阶段都有超时、重试、降级。
- 大模型惰性加载。
- 长视频自动降级视觉采样。
- 每条最终视频发布前必须 ffprobe 验证。
- 日志和 WebSocket 事件分离，不再依赖普通日志解析进度。

## 10. 新项目目录建议

```text
LocalHighlightStudio/
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/
│   │   │   ├── routes/
│   │   │   │   ├── jobs.py
│   │   │   │   ├── config.py
│   │   │   │   ├── watermark.py
│   │   │   │   ├── preview.py
│   │   │   │   └── models.py
│   │   │   └── ws/jobs.py
│   │   ├── core/
│   │   ├── media/
│   │   │   ├── ffmpeg_utils.py
│   │   │   ├── smart_concat.py
│   │   │   ├── scene_detect.py
│   │   │   ├── watermark_template.py
│   │   │   ├── watermark_renderer.py
│   │   │   ├── tail_service.py
│   │   │   └── render_service.py
│   │   ├── pipeline/
│   │   ├── providers/
│   │   │   ├── sensevoice.py
│   │   │   ├── local_vision.py
│   │   │   ├── remote_vision.py
│   │   │   └── deepseek.py
│   │   └── services/
│   └── requirements.txt
├── desktop/
│   ├── main.py
│   ├── ui/
│   ├── core/
│   │   ├── local_backend_controller.py
│   │   ├── api_job_controller.py
│   │   ├── config_manager.py
│   │   └── watermark_template_store.py
│   └── requirements.txt
├── shared/
│   ├── schemas.py
│   └── watermark_schema.py
├── tools/
│   └── ffmpeg/bin/
├── models/
├── docs/
└── tests/
```

## 11. API 契约建议

### 创建任务

```http
POST /api/jobs
```

请求：

```json
{
  "folder_path": "D:/short_drama",
  "output_dir": "D:/outputs",
  "episode_start": 1,
  "episode_end": 15,
  "clip_count_a": 5,
  "clip_count_b": 15,
  "clip_count_c": 10,
  "first_episode_clips": 1,
  "watermark_enabled": true,
  "watermark_template_id": "default_portrait",
  "highlight_mode": "keep_source_tail_only",
  "output_resolution": "720x1280",
  "user_name": "name"
}
```

响应：

```json
{
  "job_id": "...",
  "total": 3,
  "skipped": 0
}
```

### WebSocket 事件

```text
WS /api/ws/jobs/{job_id}
```

事件类型：

- `job_started`
- `video_progress`
- `stage_started`
- `stage_complete`
- `candidate_scored`
- `clip_rendered`
- `video_done`
- `video_failed`
- `job_complete`
- `notice`

### 任务结果

```http
GET /api/jobs/{job_id}
GET /api/jobs/{job_id}/clips
POST /api/jobs/{job_id}/cancel
POST /api/jobs/{job_id}/resume
```

## 12. 配置面板建议

主配置区只保留：

- 输入根目录。
- 输出目录。
- 加工集数：第几集到第几集。
- 输出数量：短/中/长三档。
- 水印模板：启用/关闭、编辑模板。
- 片尾模式。
- 输出分辨率。
- 开始处理。

高级配置折叠：

- DeepSeek API Key。
- SenseVoice / YOLO / CLIP 开关。
- 视觉 API 开关和 Key。
- GPU/CPU 编码。
- 首集覆盖数量。
- 并发数。
- 模型目录。

默认值建议：

```text
episode_start = 1
episode_end = 15
clip_count_a = 5
clip_count_b = 15
clip_count_c = 10
highlight_mode = keep_source_tail_only
output_resolution = 720x1280
watermark_enabled = true
enable_sensevoice = true
enable_yolo = true
enable_clip = true
max_concurrency = 1
```

## 13. MVP 落地路线

### 阶段 0：冻结旧逻辑，确定基线

目标：

- 不再扩展 Coze 主时间轴逻辑。
- 把两个项目各自优势模块列为迁移清单。

任务：

- 标记 HighLightEditor 中 Coze 主链路为 legacy。
- 标记 PyChramProject Electron 前端为 legacy UI。
- 统一文档和术语：任务、剧、集、候选、高光计划、最终成片。

验收：

- 有一份模块迁移表。
- 新项目目录创建。
- 可运行空壳 UI + 后端健康检查。

### 阶段 1：PyQt 前端接入 FastAPI 后端

目标：

- HighLightEditor UI 不再启动旧 `highlight_pipeline_merged.py`，改为启动本地 FastAPI。

任务：

- 新增 `LocalBackendController`，负责启动/停止 FastAPI。
- 新增 `ApiJobController`，负责创建任务、监听 WebSocket。
- ConfigPanel 参数映射到 `CreateJobRequest`。
- ProgressPanel 改为消费结构化 WebSocket 事件。

验收：

- UI 点击开始后能创建后端任务。
- 后端能推送阶段进度。
- 停止按钮能取消任务。
- 不再依赖日志文本识别阶段。

### 阶段 2：接入本地 AI 高光流水线

目标：

- 用 PyChramProject 的 LangGraph 本地模型链替换 Coze 时间轴。

任务：

- 迁入/保留 `smart_concat`、`scene_detect`、`sensevoice`、`yolo_clip`、`audio_analysis`、`highlight_scoring`、`deepseek`。
- 调整输出计划，支持 HighLightEditor 的 `duration_min`、`duration_max`、`output_number` 或 A/B/C 三档。
- DeepSeek 输出不足时用规则补位。

验收：

- 不配置 Coze 也能完成一部剧的高光候选和渲染。
- DeepSeek 不配置时仍能产出规则排序视频。
- 单剧失败不会影响下一部剧。

### 阶段 3：迁移水印模板和输出分辨率

目标：

- 保留 HighLightEditor 水印能力，并由新后端渲染。

任务：

- 迁移 `watermark_template.py`、`video_watermark.py` 的核心逻辑。
- 增加后端水印模板 API。
- 保留前端 `WatermarkTemplateDialog`。
- 渲染阶段使用 canvas overlay 缓存。
- 输出分辨率统一到 `source` 或 9:16 预设。

验收：

- 可编辑模板。
- 可预览水印。
- 最终输出视频带正确水印。
- 图片层失败能回退文本层。

### 阶段 4：迁移片尾模式和恢复机制

目标：

- 让新项目具备 HighLightEditor 的片尾结构和长任务恢复能力。

任务：

- 新增 `TailService`。
- 支持 A/B/C/D 四种片尾模式。
- 增加阶段检查点。
- 增加 `/resume` 接口。
- 发布前 ffprobe 验证最终视频。

验收：

- 暂停后可继续。
- 渲染失败可从渲染阶段恢复。
- 不同片尾模式输出符合规则。

### 阶段 5：视觉 API 补充识别

目标：

- 加一个可插拔远端视觉识别能力，增强本地模型不足场景。

任务：

- 定义 `VisionProvider` 接口。
- 实现 `RemoteVisionProvider`。
- 抽帧/短片段上传，而不是全剧上传。
- 融合远端结果到候选信号。
- 失败只 warning，不阻断主流程。

验收：

- 关闭 API 时完全本地运行。
- 开启 API 时候选评分可使用补充标签。
- API 超时不影响视频产出。

## 14. 模块迁移清单

从 HighLightEditor 迁入：

- `front_project/ui/main_window.py`
- `front_project/ui/widgets/config_panel.py`
- `front_project/ui/widgets/progress_panel.py`
- `front_project/ui/widgets/log_viewer.py`
- `front_project/ui/widgets/task_history.py`
- `front_project/ui/widgets/statistics_panel.py`
- `front_project/ui/dialogs/watermark_template_dialog.py`
- `front_project/core/watermark_template_store.py`
- `back_project/watermark_template.py`
- `back_project/video_watermark.py`
- `back_project/output_resolution.py`
- `back_project/video_ending.py`
- `back_project/source_tail_assets.py`
- `back_project/pipeline_events.py` 的结构化事件思想

从 PyChramProject 迁入：

- `backend/app/main.py`
- `backend/app/core/database.py`
- `backend/app/services/queue.py`
- `backend/app/services/job_repository.py`
- `backend/app/services/video_scan.py`
- `backend/app/services/pipeline_service.py`
- `backend/app/pipeline/graph.py`
- `backend/app/pipeline/nodes.py`
- `backend/app/services/highlight_scoring.py`
- `backend/app/providers/sensevoice.py`
- `backend/app/providers/yolo_clip.py`
- `backend/app/providers/deepseek.py`
- `backend/app/media/ffmpeg_utils.py`
- `backend/app/media/scene_detect.py`
- `backend/app/media/audio_analysis.py`
- `backend/shared/protocol/schemas.py`

需要废弃或降级为可选：

- HighLightEditor 的 `coze_api.py` 主高光时间轴调用。
- HighLightEditor 的 Coze 上传、分批、等待视频准备逻辑。
- PyChramProject 的编译 Electron UI 主线。
- 日志文本驱动进度的旧解析逻辑。

## 15. 风险与处理

### 风险 1：本地模型速度慢

处理：

- 长视频自动降级 YOLO/CLIP。
- 先 ASR + 音频 + 场景评分产出基础候选。
- YOLO/CLIP 作为增强，不作为必需。
- 提供“极速模式 / 标准模式 / 精准模式”。

### 风险 2：SenseVoice 模型体积和内存压力

处理：

- 模型惰性加载。
- 长视频按 chunk 识别。
- 失败后降级到规则/音频/视觉候选，但 UI 必须提示“语音识别降级”。

### 风险 3：DeepSeek 不稳定或未配置

处理：

- 本地规则排序必须能完成全流程。
- DeepSeek 只改变排序和标题，不影响基础时间轴。

### 风险 4：水印迁移后 FFmpeg filter 复杂

处理：

- 优先采用 HighLightEditor 的 canvas overlay 方案。
- 图片层失败回退 text-only。
- text-only 失败回退默认固定水印。
- 输出必须标记 partial 或 warning。

### 风险 5：两个项目数据结构不同

处理：

- 统一新 schema，不直接兼容所有旧字段。
- 写 adapter，而不是在核心逻辑里到处判断旧字段。

## 16. MVP 验收标准

必须满足：

- 用户选择一个包含多集视频的剧集目录。
- 系统不调用 Coze。
- 本地完成拼接、识别、评分、精排或规则排序。
- 输出至少 1 个可播放高光视频。
- 输出视频支持水印模板。
- UI 可显示阶段进度、日志、失败信息。
- 任务可取消。
- 单剧失败不影响其他剧。
- 最终生成 `manifest.json` 和任务摘要。

建议满足：

- 输出 720x1280 竖屏。
- 支持外部片尾或原集片尾。
- 支持 DeepSeek 标题。
- 支持恢复渲染阶段。

## 17. 第一版实现优先级

第一优先级：

1. PyQt UI 接 FastAPI。
2. 本地高光流水线跑通。
3. DeepSeek 可选精排。
4. 基础水印模板渲染。
5. 输出 manifest。

第二优先级：

1. 完整片尾模式。
2. 恢复处理。
3. 任务历史和统计接新 SQLite。
4. 水印预览。

第三优先级：

1. 视觉 API 补充识别。
2. 模糊打码版。
3. 自动更新。
4. 多机任务记录服务。

## 18. 推荐最终用户文案

主界面不要出现 “Coze”“模型工作流” 这类技术词。建议使用：

```text
本地 AI 分析
智能识别高光
输出数量
视频时长
水印模板
片尾模式
开始处理
```

高级设置中才出现：

```text
DeepSeek 精排
本地语音识别
本地视觉识别
远端视觉补充
GPU 编码
```

## 19. 最终推荐方案

新项目不要简单地“把两个项目拼在一起”，而是做一次职责重组：

- `HighLightEditor` 做产品壳和媒体包装能力。
- `PyChramProject` 做 AI 识别和任务服务能力。
- Coze 主链路退出核心流程。
- DeepSeek 只做精排和标题。
- 远端视觉 API 未来作为插件增强。

这样得到的是一个更稳的产品：用户交互沿用成熟 PyQt 工具，AI 分析从云工作流改成本地可控流水线，水印和片尾继续保持商业化素材产出的细节，后续还能逐步加视觉 API、模糊打码、自动更新，而不会再次被单个远端工作流绑死。
## 2026-07-09 配置契约补充

- 前端 `episode_end=0` 表示“当前最新集”，后端创建任务和 worker 必须在扫描到每部剧的实际集数后再展开到最后一集。
- 前端的 `duration_min` / `duration_max` 是渲染计划的硬性时长区间来源，后端 A/B/C 三档只能在该区间内均分，不允许继续使用写死的 2-3、3-8、8-14 分钟。
- 前端的 `output_number` 表示每部剧期望生成的准确数量，并同步拆分为 `clip_count_a + clip_count_b + clip_count_c`。后端收到异常 payload 时要重新归一；单片失败继续使用备用候选补位。最终成功数不足 `output_number` 时保留并登记全部实际产出，任务正常完成，同时向用户提示设置数、实际数、缺少数和原因。

## 20. 企业级产品目标与用户角色

本项目不只是“自动找片段”，而是要形成完整的短剧高光生产闭环：

```text
素材接入 → 内容理解 → 高光决策 → 自动渲染 → AI/人工审片 → 批量交付 → 反馈优化
```

目标用户：

| 用户 | 主要需求 |
|---|---|
| 内容运营 | 快速得到可发布的高光、预告、反转和人物线视频 |
| 剪辑人员 | 能看懂 AI 为什么选择，能改单片并重渲染 |
| 制作团队 | 批量稳定、结果可追溯、模型和版本可回滚 |

产品成功标准从“能生成 MP4”升级为：稳定、可解释、可审片、可重试、可复现、可交付。

## 21. AI 仿真人剧和 AI 漫剧专项需求

AI 仿真人/漫剧相对于真人短剧增加以下风险：人物脸部、发型和服装漂移，画风变化，口型与配音不同步，字幕遮挡角色，AI 生成瑕疵影响观感。因此任务开始前必须生成素材质量报告，至少检查：

- 分辨率、帧率、码率、编码、音频流；
- 音量过低、削波、静音和音画同步；
- 黑帧、重复帧、静帧和异常长镜头；
- 字幕轨、字幕安全区和字幕残留；
- 角色脸部清晰度、遮挡和相邻镜头一致性；
- 画面闪烁、人物形变、道具变化和场景突变。

建议新增可选质量信号：

```text
character_consistency_score  角色外观连续性
style_consistency_score      画风连续性
lip_sync_score               口型和配音同步
subtitle_sync_score          字幕和语音同步
generation_artifact_penalty  生成瑕疵惩罚
```

这些信号作为评分和风险提示，不应一律自动淘汰。AI 漫剧的画面不应因为缺少真实人物检测而被判为无效，YOLO/CLIP 必须支持正常降级。

后续建立三类索引：

```text
角色 ID → 名称、脸部/声音特征、出现时间
场景 ID → 地点、风格、主要颜色、出现时间
事件 ID → 人物、台词、动作、冲突、结果、时间范围
```

这样可以支持“男女主线”“复仇线”“反派线”“某角色高光”等主题剪辑。

## 22. 企业级目标架构

```text
素材接入层
  ├─ 文件扫描、剧集识别、镜头切分、媒体质量检查
  └─ 素材指纹、角色/场景/字幕/音轨抽取
        ↓
内容理解层
  ├─ ASR、OCR、字幕、角色、场景、动作、情绪、镜头类型
  ├─ 剧情时间线、人物关系、事件图谱
  └─ AI 仿真人/漫剧一致性指标
        ↓
高光决策层
  ├─ 候选生成、叙事完整性、钩子、冲突、反转、情绪峰值
  ├─ 时长规划、去重、剧集配额、传播模板
  └─ RenderPlan
        ↓
媒体生产层
  ├─ 切割、拼接、字幕、片尾、水印、封面、编码
  └─ FFprobe 质量校验和产物清单
        ↓
运营交付层
  ├─ 审片、批量筛选、重渲染、导出
  └─ 人工反馈和效果指标
```

代码职责建议逐步收敛为：

```text
backend/app/
├─ api/                 REST/WebSocket
├─ domain/              Candidate、RenderPlan、JobState、EpisodeGraph
├─ orchestration/       PipelineRunner、RecoveryManager、ResourceManager
├─ providers/            ASR、Vision、CLIP、LLM、TTS 适配器
├─ media/                Probe、Cut、Concat、Subtitle、Watermark、Validate
├─ services/             Job、Model、Artifact、Config、Review
└─ infrastructure/      SQLite、日志、文件存储、下载器
```

LangGraph 节点只负责编排和状态传递，复杂业务规则放入领域对象和服务，避免继续把所有逻辑堆在大型 `nodes.py` 中。

## 23. 高光逻辑升级 PRD

### 23.1 从单一总分升级为多目标评分

高光不能只依赖音量、画面变化或关键词。候选必须保存各分项：

```text
hook_score              前 1～3 秒吸引力
conflict_score          冲突和对抗
emotion_score           情绪峰值
reversal_score          反转和意外
narrative_score         片段自洽和完整
character_score         角色辨识度和人物线价值
dialogue_score          台词信息密度
visual_score            画面变化和可看性
audio_score             配音、音乐、音效峰值
continuity_score        角色、场景、音画连续性
publishability_score    实际可发布程度
quality_penalty         黑帧、重复、错位、瑕疵惩罚
```

总分仅用于排序，必须同时保存原值、归一化值、权重、provider 版本和解释。

### 23.2 候选生成类型

候选生成覆盖：台词冲突窗口、情绪峰值前后、反转前铺垫、角色首次亮相、关键道具出现、悬念中断点、片尾前未完成动作、连续 2～3 个镜头组成的完整事件。候选边界应扩展到自然镜头和完整句子边界，禁止使用固定秒数粗暴截断。

### 23.3 高光模板

内置并可配置以下模板：

| 模板 | 内容结构 | 适用场景 |
|---|---|---|
| 反转型 | 铺垫 → 误导 → 反转 | 身份揭示、复仇 |
| 冲突型 | 挑衅 → 升级 → 结果 | 婚恋、豪门、对抗 |
| 情绪型 | 累积 → 峰值 → 余波 | 离别、误会、救赎 |
| 悬念型 | 问题 → 线索 → 戛然而止 | 连载引流 |
| 人物型 | 出场 → 代表台词 → 记忆点 | 角色宣传 |
| 预告型 | 多镜头 → 高密度信息 → CTA | 下一集预告 |

每种模板可定义时长、钩子、字幕、封面、片尾和导出规则。

### 23.4 时长规则

建议按内容密度规划时长，而不是只固定三档：

- 15～30 秒：单一冲突或一句反转；
- 30～60 秒：一个完整动作或对话回合；
- 60～120 秒：冲突加结果；
- 120～180 秒：铺垫、升级、反转；
- 180 秒以上：完整剧情线或预告合集。

最终保存 `planned_duration_sec`、`actual_duration_sec`、片尾预算和调整原因。片尾不能挤压正文到破坏叙事完整性。

### 23.5 DeepSeek 边界

DeepSeek 只负责候选排序、标题、钩子类型、选择理由和故事线去重，不直接生成未经校验的时间轴，不替代本地模型识别，不得成为无 Key 时的阻断点。

## 24. 统一 RenderPlan 和产物契约

每个候选在渲染前生成不可变的计划：

```json
{
  "candidate_id": "c-001",
  "start_sec": 132.4,
  "body_end_sec": 418.8,
  "source_tail_enabled": true,
  "source_tail_duration_sec": 8.0,
  "external_ending_duration_sec": 5.0,
  "planned_duration_sec": 299.4,
  "duration_min_sec": 120.0,
  "duration_max_sec": 300.0,
  "duration_status": "within_range",
  "adjustment_reason": "expanded_to_scene_boundary",
  "policy_version": "render-v1"
}
```

媒体层严格执行计划，渲染后使用 FFprobe 校验：实际时长、分辨率、音视频流、编码、字幕、黑帧、音量和文件完整性。`manifest.json` 记录每个片段的计划、实际结果、模型版本、片尾状态、水印状态和失败原因。

## 25. 任务恢复、性能和资源治理

任务状态统一为：

```text
PENDING → SCANNING → ANALYZING → SELECTING → RENDERING → VALIDATING → SUCCEEDED
                         ├──────────────→ FAILED_RETRYABLE → RETRYING
                         └──────────────→ FAILED_FINAL
PENDING/RUNNING → CANCEL_REQUESTED → CANCELLED
```

每阶段持久化开始时间、结束时间、尝试次数、输入哈希、输出哈希、模型版本、checkpoint 和错误码。程序重启后检查产物，合法则复用，缺失或校验失败则从最近安全阶段恢复。

默认资源并发：GPU 模型 1、FFmpeg 1、CPU 分析 1～2、DeepSeek 1～3。重 CPU/GPU 和外部进程不得阻塞 FastAPI 事件循环。任务开始前检查模型完整性、磁盘空间、FFmpeg、显存和输入媒体质量。

## 26. 结果审片和运营功能

后续桌面端从“进度展示器”升级为“结果审片器”，必须支持：

- 视频预览和缩略图时间线；
- 按高光类型、分数、时长、角色线筛选；
- 通过、拒绝、需修改、重复、剧情不完整、字幕问题、AI 瑕疵等标签；
- 单片重试和重新渲染；
- 批量导出不同平台规格；
- 自动生成标题、简介、封面候选；
- 打开输出目录和复制产物路径；
- 任务历史、搜索、统计和失败分析。

字幕和音频能力应逐步补齐：ASR 与原字幕对齐、说话人绑定、关键词高亮、断句、字幕安全区、音量归一化、背景音乐 ducking、字幕烧录和外挂字幕双模式。

## 27. 打包和更新 PRD

### 27.1 发布形态

第一阶段以 Windows onedir 作为正式开发和发布基线，桌面端、sidecar、FFmpeg 和资源可独立替换。模型权重放入用户数据目录，通过模型中心按需安装。Full 单文件只作为离线专项包，不作为日常唯一测试对象。

### 27.2 正式目录结构

```text
LocalHighlightStudio/
├─ LocalHighlightStudio.exe
├─ sidecar/ai-clipper-sidecar.exe
├─ ffmpeg/bin/ffmpeg.exe
├─ ffmpeg/bin/ffprobe.exe
├─ data/model_catalog.json
├─ manifest.json
└─ README_FIRST_RUN.txt
```

用户数据统一放在 `%LOCALAPPDATA%\LocalHighlightStudio\` 下，包括 `models/`、`downloads/`、`data/`、`logs/`、`jobs/` 和 `config.json`。

### 27.3 发布硬性要求

- 发布包不得含 `.env`、API Key、私钥、测试许可证、用户数据库和日志；
- 构建产物不得含模型缓存、`.pytest_cache` 和临时媒体；
- `manifest.json` 包含版本、Git commit、组件哈希、构建时间和协议版本；
- 模型清单记录版本、大小、SHA-256、必需文件和下载地址；
- 模型通过 `.part`、临时目录、哈希校验和原子替换安装；
- 桌面端和 sidecar 启动时进行版本握手；
- 无模型时进入模型中心或明确降级，不得静默失败。

### 27.4 组件更新策略

| 组件 | 更新频率 | 规则 |
|---|---|---|
| 桌面端 | 高频 | 不覆盖模型和用户配置 |
| sidecar/API | 中频 | 与桌面端保持协议兼容 |
| FFmpeg | 低频 | 单独验证编码和滤镜 |
| 模型权重 | 独立发布 | 只替换对应模型 |
| 模型清单 | 中频 | 固定版本，不使用不可追溯的 latest |
| 用户配置/任务 | 持久保留 | 更新前备份，必要时迁移 |

更新流程：退出程序 → 确认 sidecar 退出 → 备份配置/数据库 → 校验新包 → 临时目录解压 → 原子替换 → 启动握手 → 小样本验收。保留最近两个版本用于回滚。

## 28. 企业级项目维护规则

建议新增和持续维护：

- `CHANGELOG.md`；
- `RELEASE_CHECKLIST.md`；
- `CONTRIBUTING.md`；
- API/协议兼容矩阵；
- 模型兼容矩阵；
- 错误码表；
- 数据迁移脚本；
- 日志轮转和任务清理策略；
- 固定真实片库和人工标注集；
- 每周处理耗时、失败率、人工通过率和重复率报告。

每次功能开发必须经过：需求 → schema/数据库变更 → 验收标准 → mock → 后端 → 真实模型 → UI → 日志错误码 → 测试 → 文档 → 版本发布。禁止从 UI 事件处理函数直接新增模型推理、FFmpeg 调用或复杂业务决策。

## 29. 后续开发阶段和验收

### 阶段 A：稳定性和发布基线（P0，4～6 周）

- [ ] 冻结并分类当前未提交改动；
- [ ] 修复 `.env` 不得进入发布包；
- [ ] 统一共享协议、版本号和启动握手；
- [ ] 统一模型目录和模型状态；
- [ ] 完成 compile、smoke、pytest 和干净环境启动。

验收：批量任务可完成，失败可定位，发布包不带密钥，桌面端和 sidecar 版本不漂移。

### 阶段 B：高光质量和 AI 漫剧适配（P0/P1，6～8 周）

- [ ] RenderPlan；
- [ ] 多目标评分和分项解释；
- [ ] 角色、场景、事件索引；
- [ ] 角色一致性、画风、口型、字幕质量信号；
- [ ] 高光类型模板；
- [ ] 建立 20～50 部剧的固定测试集。

验收：人工可发布率、重复率、时长误差和各高光类型命中率可量化比较。

### 阶段 C：审片和批量生产（P1，6～8 周）

- [ ] 结果审片页；
- [ ] 单片重试和重渲染；
- [ ] 批量筛选、字幕、封面和平台导出；
- [ ] 人工反馈标签和效果统计；
- [ ] 失败原因聚合。

验收：运营人员可以独立完成导入、处理、审片、修改和导出。

### 阶段 D：企业交付（P2，持续）

- [ ] 自动更新器、签名和 Beta/RC/Stable 通道；
- [ ] 模型版本管理和回滚；
- [ ] 团队配置模板；
- [ ] 数据反馈和自动调参；
- [ ] 可选多机任务分发。

## 30. 统一验收命令

```powershell
cd E:\myProject\LocalHighlightStudio
python tools\local_smoke_check.py
python -m compileall backend\app backend\shared
python -m compileall desktop\core desktop\ui desktop\main.py
python -m pytest tests -q
python tools\build_release.py
Get-ChildItem .\dist -File -Recurse |
  Get-FileHash -Algorithm SHA256 |
  Export-Csv .\dist\SHA256SUMS.csv -NoTypeInformation
```

正式发布还必须在干净 Windows 用户目录完成一次真实小样本任务，并保存构建日志、Git commit、模型清单、SHA-256、变更说明、已知问题和回滚包。

## 31. 最终产品完成标准

项目达到企业级短剧生产工具水平，需要同时满足：

1. 真人、AI 仿真人和 AI 漫剧素材均可处理，并有明确的降级策略。
2. 批量任务可取消、重试、恢复，单剧失败不阻断批次。
3. 高光选择可解释，具有剧情完整性、角色线和模板化能力。
4. 每个输出都有 RenderPlan、manifest、实际媒体信息和失败审计。
5. 用户能审片、改单片、重渲染和批量导出。
6. 程序、sidecar、FFmpeg 和模型可以独立更新，用户数据不会被覆盖。
7. 正式包不含密钥、开发数据和临时文件，具备校验、备份和回滚能力。
8. 有固定片库、人工反馈和版本对比数据，模型和权重调整不再依赖主观判断。

在达到以上标准前，优先投入稳定性、质量解释、AI 漫剧适配和审片闭环；暂缓无基准的模型堆叠、复杂云端化和大量装饰性功能。

## 32. 现阶段实现审计与 PRD 修正

### 32.1 已经不应再作为开发任务的内容

以下内容已完成或已被当前架构替代，不应继续按“迁移任务”重复开发：

- `HighLightEditor/front_project`、`back_project` 不再是当前活动目录，当前实现以 `desktop/`、`backend/`、`shared/` 为准。
- Coze 不再参与主时间线和主高光链路，远端视觉能力只能作为未来可选 provider。
- 桌面端不再直接启动旧 `highlight_pipeline_merged.py`，由 `LocalBackendController` 管理本地 sidecar。
- 任务进度不再以普通日志文本为事实来源，后端阶段事件、任务完成事件和结构化结果为准。
- 四种片尾模式、外部片尾文件夹轮询、水印模板校验、输出分辨率校验已进入实际后处理链路。
- `user_name` 文件名标识和 `final_video_bitrate_kbps` 已经是正式任务快照字段，不应再作为概念方案重复设计。
- `--full` 不再代表旧的“把全部内容追加进一个超大 EXE”的默认交付方式；当前正式交付以目录包、便携 ZIP 和安装器为主，Full 只保留兼容或离线渠道语义。

### 32.2 已实现但必须补充真实验收的内容

以下功能代码已经存在，但不能仅以单元测试作为完成标准：

1. 打包后桌面端启动 sidecar、FFmpeg 路径定位、模型路径定位。
2. 安装器首次安装、更新器停止进程、组件替换和失败回滚。
3. 模型中心从用户目录安装 SenseVoice、YOLO、CLIP 后，后端真实加载并执行任务。
4. 极短真实 MP4 的切割、片尾拼接、分辨率、水印、最终码率和 FFprobe 验收。
5. 任务取消、单剧失败、部分成功、进程重启后的恢复行为。
6. Windows 中文路径、无管理员权限、无 GPU 和缺少模型时的降级行为。

### 32.3 当前已知的实现约束

- 根目录直接执行 `pytest` 可能因未设置模块路径而出现 `ModuleNotFoundError: app`；统一从根目录执行时必须设置 `PYTHONPATH=backend;desktop`，或补充项目级 pytest 配置。
- 当前 `packaging/release.json` 产品版本为 `1.0.2`、协议版本为 `1`，更新 feed 仍为空，自动更新尚未达到对外生产发布状态。
- 当前发布元数据允许 manifest 管理的 runtime `.env`，该文件只能包含非敏感运行配置；任何 DeepSeek Key、私钥、许可证生成材料和用户配置都必须位于用户数据目录，不得被打入正式包。
- 当前模型路径在不同运行形态下支持随包模型或用户模型，下一阶段应固定“正式标准版用户模型优先”的策略，并增加迁移、覆盖和回滚规则。
- SenseVoice 仍有中文路径和 ModelScope 运行时兼容处理，不能仅凭“文件存在”判断模型健康，必须保留实际加载探针。
- 片尾边界检测仍以启发式/融合探测为主，角色一致性、画风一致性、口型同步和字幕同步还没有成为正式评分指标。

## 33. 以当前代码为准的后续开发路线

### P0-A：把现有闭环变成可发布闭环

目标：先保证 v1.0.x 在干净 Windows 环境可重复安装、运行和更新。

- [ ] 增加根目录 `pytest.ini` 或 `pyproject.toml`，统一 `backend`、`desktop` 的测试导入路径。
- [ ] 生成极短真实媒体 fixture，验证实际 FFmpeg 输出，而不是只 mock 媒体调用。
- [ ] 用正式目录包完成一次端到端：启动 → 模型状态 → mock 任务 → 真实小样本 → 打开输出目录。
- [ ] 验证安装器和更新器：旧版本 → 新版本、配置保留、模型保留、失败回滚。
- [ ] 固化 `manifest.json`、组件版本、协议版本和 SHA256 的发布验收。
- [ ] 增加发布包敏感信息扫描，明确 runtime `.env` 的允许字段白名单。

完成标准：发布包在没有开发环境、没有源码路径、无管理员权限的 Windows 用户目录中可运行，并能完成一个真实小样本任务。

### P0-B：统一事件、状态和恢复模型

当前 manifest 和 summary 已经较完整，下一步应统一运行过程契约：

```json
{
  "schema_version": 2,
  "event_id": "evt-...",
  "job_id": "job-...",
  "task_id": "task-...",
  "event_type": "stage_complete",
  "stage": "watermark",
  "stage_index": 8,
  "stage_total": 10,
  "percent": 84.0,
  "code": "WATERMARK_APPLIED",
  "detail": "水印已应用",
  "action": "继续",
  "payload": {}
}
```

需要完成：

- [ ] 所有阶段事件增加 `code/detail/action`。
- [ ] 前端只根据结构化字段显示进度和恢复建议。
- [ ] 为扫描、ASR、视觉、候选、精排、渲染、后处理、校验落盘 checkpoint。
- [ ] 保存输入指纹、配置 hash、模型版本和输出指纹。
- [ ] 配置改变时按影响范围选择恢复起点：输出设置从渲染恢复，模型设置从分析恢复，集数变化从拼接恢复。
- [ ] 增加真正的 `/resume` 行为和运行中任务重启恢复。

### P1-A：AI 仿真人/漫剧质量层

不要立即增加更多模型，先建立质量报告和可观测指标：

- [ ] 输入媒体质量报告：黑帧、静帧、重复帧、音量、音画同步、字幕和异常镜头。
- [ ] 相邻镜头角色 embedding 相似度。
- [ ] 角色服装、发型、主要颜色和画风漂移提示。
- [ ] 配音与口型同步的可选指标。
- [ ] 字幕和语音时间对齐、字幕安全区和残留检查。
- [ ] AI 生成瑕疵标注，不直接把所有瑕疵片段淘汰。
- [ ] 真人、仿真人、动漫三种素材类型的评分配置分开管理。

第一版质量层只做“提示和轻度惩罚”，不做不可解释的硬过滤。先积累人工审片标签，再调整权重。

### P1-B：高光选择器升级

现有高光评分、精确数量和候选补位已经具备生产基础，下一步应增加：

- [ ] `hook/conflict/emotion/reversal/narrative/character/continuity/publishability` 分项分数。
- [ ] P10/P50/P90 或 MAD 的输入内归一化。
- [ ] 反转、冲突、情绪、悬念、人物、预告六类模板。
- [ ] 故事线和角色线去重，而不只是时间重叠去重。
- [ ] 前 1～3 秒钩子和结尾留钩的独立评分。
- [ ] 计划时长和实际时长误差报表。
- [ ] 结果页显示选择理由和主要扣分原因。

DeepSeek 仍只负责排序、标题、类型和解释；本地规则必须能独立完成时间轴和渲染。

### P1-C：审片生产闭环

现有结果总览已能展示计划数、完成数、失败数和后处理状态，下一阶段从总览升级为审片：

- [ ] 缩略图/视频预览。
- [ ] 按分数、类型、角色线、时长、失败状态筛选。
- [ ] 通过、拒绝、需修改、重复、剧情不完整、字幕问题、AI 瑕疵标签。
- [ ] 单片重试、单片修改 RenderPlan、单片重渲染。
- [ ] 批量导出平台规格、标题、封面和字幕。
- [ ] 反馈标签写入任务数据库和可导出的评估数据集。

## 34. 当前正式测试与发布门禁

### 34.1 开发机检查

```powershell
cd E:\myProject\LocalHighlightStudio
$env:PYTHONPATH = 'backend;desktop'
python tools\local_smoke_check.py
python -m compileall backend\app backend\shared
python -m compileall desktop\core desktop\ui desktop\main.py
python -m pytest tests -q
```

### 34.2 后端健康检查

```powershell
cd E:\myProject\LocalHighlightStudio
$env:LICENSE_DEV_SKIP = 'on'
$p = Start-Process python -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8765') -WorkingDirectory '.\backend' -WindowStyle Hidden -PassThru
try {
  Invoke-RestMethod http://127.0.0.1:8765/health
  Invoke-RestMethod http://127.0.0.1:8765/api/models/status
} finally {
  if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force }
}
```

### 34.3 当前组件化发布流程

源码级构建：

```powershell
python tools\build_release.py build-desktop --clean-build
python tools\build_release.py build-sidecar --clean-build
python tools\build_release.py build-updater --clean-build
python tools\build_release.py build-update-launcher --clean-build
python tools\build_release.py assemble --channel standard
python tools\build_release.py verify --channel standard
```

用户交付入口：

```powershell
.\tools\package_release_directory.ps1
.\tools\package_portable_zip.ps1
.\tools\package_offline_installer.ps1
```

组件更新包只有在存在旧版本 manifest 时生成：

```powershell
python tools\build_release.py update-bundle --channel standard --component all `
  --base-manifest D:\path\to\installed-1.0.1-manifest.json
```

### 34.4 发布阻断条件

出现以下任一情况不得发布 Stable：

- 发布包无法在干净目录启动或 sidecar 握手失败；
- manifest 中组件哈希与文件不一致；
- 发现敏感字段、用户配置或未授权许可证材料；
- 模型下载后不能被后端真实加载；
- 真实小样本没有生成可 probe 的最终 MP4；
- 更新包不能校验、回滚或保留用户配置/模型；
- 协议不兼容但发布没有同时更新 desktop 和 sidecar。

## 35. 文档同步规则

以后以下内容变化时必须同时更新本 PRD、`README.md` 和 `RUNBOOK.md`：

- 运行入口、端口、环境变量和模型目录；
- API/WebSocket schema；
- 输出目录、manifest 和 job summary；
- 打包命令、安装器、更新器和回滚；
- 版本号、协议版本和组件兼容矩阵。

专项文档的职责如下：

| 文档 | 职责 |
|---|---|
| 本文 | 产品目标、当前状态、总体架构和优先级路线 |
| `docs/项目综合优化与后续开发执行总计划.md` | 综合执行清单、维护和发布细节 |
| `docs/企业级短剧与AI仿真人漫剧后续开发路线.md` | AI 仿真人/漫剧、高光质量和企业化路线细节 |
| `docs/LocalHighlightStudio打包优化与差异更新方案.md` | 组件化构建、安装器和差异更新实现细节 |
| `docs/20260708-双项目融合方案实现审计与后续执行步骤.md` | 已完成 P0 修复和历史审计记录 |

若专项文档与本文冲突，以当前代码和本文的“2026-07-17 当前实现摘要”优先，并在下次版本中修正专项文档。

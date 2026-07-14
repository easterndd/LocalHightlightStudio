# Implementation Status

Last updated: 2026-06-30.

## Delivered

- Clean project created at `E:\myProject\LocalHighlightStudio`.
- HighLightEditor PyQt desktop shell is under `desktop/`.
- PyChramProject FastAPI backend and local AI pipeline are under `backend/`.
- Shared protocol schemas are under `shared/`.
- PyQt Start flow creates FastAPI jobs through `POST /api/jobs`.
- PyQt progress flow listens through `WS /api/ws/jobs/{job_id}`.
- `/api` route aliases are available while legacy backend routes remain enabled.
- `episode_start` and `episode_end` are passed end to end and drive concat selection.
- Watermark templates are applied in the backend render postprocess.
- Output resolution is applied in the backend render postprocess.
- Source-tail modes are applied in the backend render postprocess.
- Machine-code activation documentation and generator are available.
- Job output documentation is available and `job_summary.json` now includes a
  per-drama output document list.
- The legacy blur review/editor workflow has been removed from the desktop and
  the old compatibility packages `desktop/front_project` and
  `desktop/back_project` are no longer part of the project.
- Watermark font discovery now lives in `desktop/core/font_discovery.py`.
- Coze compatibility code has been removed; Start-processing uses only FastAPI.
- CodeGraph is installed and initialized for this project.

## Current Pipeline

```mermaid
flowchart TB
    UI["PyQt desktop"] --> Job["POST /api/jobs"]
    Job --> Queue["Backend queue"]
    Queue --> Concat["Concat episode_start..episode_end"]
    Concat --> ASR["SenseVoice ASR"]
    Concat --> Vision["YOLO / CLIP"]
    Concat --> Audio["Audio peaks"]
    ASR --> Score["Local scoring"]
    Vision --> Score
    Audio --> Score
    Score --> Rank["DeepSeek rank or local fallback"]
    Rank --> Render["FFmpeg render"]
    Render --> Tail["Source tail / external ending"]
    Tail --> Size["Output resolution"]
    Size --> Watermark["Watermark"]
    Watermark --> Output["MP4 + manifest.json"]
    Output --> WS["WebSocket progress"]
    WS --> UI
```

## Known Limits

- Source-tail detection currently uses a conservative heuristic: it cuts the
  last few seconds of each episode from the concat video using `episode_time_map`.
  A later upgrade can replace this with model-backed tail boundary detection.
- Desktop runtime verification still requires PyQt6 to be installed locally.
- Full AI pipeline verification requires FFmpeg plus local SenseVoice, YOLO, and
  CLIP model assets.
- The folder contains a `.git` directory name, but it is not a valid Git repo in
  the current workspace.

## Acceptance Commands

```powershell
python tools/local_smoke_check.py
.\tools\start_backend.ps1
python backend\tools\generate_license.py 1A2B-3C4D-5E6F-7890 --edition pro
```

Then open:

```text
http://127.0.0.1:8765/health
```

Expected response:

```json
{"status":"ok","version":"0.1.0"}
```

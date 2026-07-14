# Architecture

## Runtime Shape

```mermaid
flowchart TB
    UI["PyQt6 Desktop"] --> API["FastAPI Backend"]
    API --> Queue["Job Queue"]
    Queue --> Graph["Local AI Pipeline"]
    Graph --> Media["FFmpeg Render Services"]
    Media --> Output["MP4 + manifest.json"]
    API --> DB[("SQLite")]
    API --> WS["WebSocket Events"]
    WS --> UI
```

## Ownership

- `desktop/core/api_job_controller.py` owns the Phase 1 REST/WebSocket job bridge.
- `desktop/core/local_backend_controller.py` owns local backend startup and health checks.
- `backend/app/api/routes` owns HTTP contracts.
- `backend/app/api/ws/jobs.py` owns job progress streaming.
- `backend/app/pipeline` owns local ASR, vision, scoring, ranking, and render orchestration.
- `backend/app/media` owns FFmpeg, watermark, ending, resolution, and tail composition.

## Migration Decisions

- HighLightEditor PyQt remains the product shell.
- PyChramProject FastAPI remains the job and AI pipeline base.
- Coze is not part of this project; all processing uses the local FastAPI pipeline.
- `/api` is the preferred public prefix, while legacy PyChramProject routes stay enabled for compatibility.

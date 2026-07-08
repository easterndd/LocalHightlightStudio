# Phase 2 Contract Check

Status: partially implemented.

This phase extends the Phase 1 FastAPI bridge so the PyQt shell can pass the
processing contract required by the fusion PRD:

- episode window: `episode_start` to `episode_end`
- output owner/name: `user_name`
- output root: `output_dir`
- watermark: `watermark_enabled`, `watermark_template_id`,
  `watermark_template_path`
- ending/tail mode: `highlight_mode`
- output size: `output_resolution_mode`, `output_resolution_preset`,
  `output_width`, `output_height`

## Implemented

- `desktop/core/api_job_controller.py` sends the extended job payload to
  `POST /api/jobs`.
- `backend/app/api/routes/jobs.py` accepts and persists the extended fields into
  the backend app config before enqueueing the job.
- `backend/app/services/job_repository.py` creates task records from the
  inclusive episode window instead of always selecting the first N episodes.
- `backend/app/services/pipeline_service.py` uses the same episode window when
  creating or reusing concat videos.
- `shared/protocol/schemas.py` and `backend/shared/protocol/schemas.py` allow
  forward-compatible fields so the desktop and backend can evolve without
  breaking the first bridge.

## Verified

- Python AST parse succeeds across the project.
- Backend app import succeeds with optional file logging fallback.
- `CreateJobRequest` accepts the extended payload fields.
- `AppConfig.model_copy(update=...)` preserves the new contract values.

## Remaining Work

- Replace the remaining Coze-oriented desktop pipeline paths after the FastAPI
  path has production parity.
- Add a true integration test that creates a tiny source folder and verifies the
  `/api/jobs` to WebSocket progress flow end to end.

## Completed Later

- Source-tail mode selection is connected to the render node.
- The render node now generates a local source-tail manifest from the concat
  video and `episode_time_map`.

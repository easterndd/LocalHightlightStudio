# Phase 1 Acceptance

## Goal

Clicking Start in the PyQt desktop creates a FastAPI job and receives progress
through WebSocket.

## Implemented

- Copied `HighLightEditor/front_project` to `desktop/`.
- Copied `PyChramProject/backend` to `backend/`.
- Copied shared protocol schemas to `shared/`.
- Migrated watermark, ending, source-tail, and output-resolution modules into
  `backend/app/media/`.
- Added `/api` route aliases for jobs, config, license, models, preview, and job WebSocket.
- Added `LocalBackendController` for desktop-managed backend startup.
- Added `ApiJobController` for REST job creation and WebSocket progress.
- Rewired the main Start flow to use `ApiJobController`.

## Completed Later

- `CreateJobRequest` now accepts the extended processing contract.
- Episode range, watermark, highlight mode, and output resolution are passed from
  PyQt to FastAPI.
- Watermark, output resolution, and source-tail rendering are connected to
  `clip_render`.
- `tools/local_smoke_check.py` covers import and API contract smoke checks.

## Remaining Hardening

- Add resume checkpoints and `/api/jobs/{job_id}/resume`.
- Add a true media integration test with tiny generated videos.

# Repository Guide

## Purpose

LocalHighlightStudio is a local AI highlight clipping tool that combines a PyQt
desktop shell with a FastAPI backend and local AI/media pipeline.

## Map

- `desktop/`: PyQt UI and desktop controllers.
- `backend/`: FastAPI API, queue, local AI pipeline, media rendering.
- `shared/`: shared Pydantic schemas and protocol contracts.
- `docs/`: product, architecture, plans, runbooks, ADRs.
- `tools/`: helper tooling and optional bundled binaries.
- `tests/`: project-level tests.

## Architecture Rules

- The primary timeline path must not depend on Coze.
- Desktop code talks to backend through REST and WebSocket contracts.
- Backend route aliases under `/api` are the preferred public contract.
- Long-running work goes through the backend queue and emits WebSocket events.
- Watermark, ending, and output resolution logic belongs in backend media services.

## Working Rules

- Check `git status` before changes when this becomes a git repository.
- Keep copied legacy files out of active paths unless they are intentionally wrapped.
- Do not add secrets, logs, build artifacts, model caches, or local databases.
- Prefer small vertical slices with verification over broad rewrites.
- Update docs when API contracts or module ownership changes.

## Verification

- Backend import check: `cd backend; python -m compileall app shared`
- Desktop import check: `cd desktop; python -m compileall core ui main.py`
- Backend smoke: `cd backend; $env:LICENSE_DEV_SKIP="on"; python -m uvicorn app.main:app --host 127.0.0.1 --port 8765`

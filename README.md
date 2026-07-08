# LocalHighlightStudio

LocalHighlightStudio is the clean fusion project for the local AI highlight editor.

It keeps the PyQt desktop experience from `HighLightEditor`, keeps the FastAPI and
local AI pipeline from `PyChramProject`, and moves Coze out of the primary
highlight timeline path.

## Project Map

- `desktop/`: PyQt desktop shell copied from `HighLightEditor/front_project`.
- `backend/`: FastAPI backend and local AI pipeline copied from `PyChramProject/backend`.
- `shared/`: shared protocol schemas.
- `docs/`: PRD, architecture notes, ADRs, and execution plans.
- `tools/`: local tooling such as FFmpeg and CodeGraph helpers.
- `models/`: local model assets.
- `tests/`: project-level tests.

## Current Milestone

The PRD fusion path is wired as a local-first vertical slice:

1. PyQt starts or reuses a local FastAPI backend.
2. PyQt creates a job through `POST /api/jobs`.
3. PyQt listens to progress through `WS /api/ws/jobs/{job_id}`.
4. Backend runs the local AI pipeline and render postprocess.
5. Render postprocess applies source-tail/external ending, output resolution,
   and watermark.

See:

- `RUNBOOK.md` for operations and handoff.
- `docs/IMPLEMENTATION_STATUS.md` for delivery status.
- `docs/LICENSE_ACTIVATION.md` for machine-code activation.
- `docs/OUTPUT_ARTIFACTS.md` for generated output documents.
- `docs/PHASE_3_RENDER_POSTPROCESS.md` for render postprocess details.

## Development

Install backend dependencies:

```powershell
cd backend
python -m pip install -r requirements.txt
```

Install desktop dependencies:

```powershell
cd desktop
python -m pip install -r requirements.txt
```

Run backend manually:

```powershell
.\tools\start_backend.ps1
```

Run desktop:

```powershell
cd desktop
python main.py
```

Update CodeGraph after code changes:

```powershell
& "$env:APPDATA\npm\codegraph.cmd" sync .
```

Run smoke checks:

```powershell
python tools\local_smoke_check.py
```

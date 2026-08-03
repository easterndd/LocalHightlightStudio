# LocalHighlightStudio

LocalHighlightStudio is the clean fusion project for the local AI highlight editor.

It keeps the PyQt desktop experience from `HighLightEditor` and the FastAPI/local
AI pipeline from `PyChramProject`. Coze is not used or supported.

## Project Map

### Source directories

| Path | Responsibility | Keep in Git |
| --- | --- | --- |
| `desktop/` | PyQt UI, desktop controllers, and desktop assets | Yes |
| `backend/` | FastAPI routes, queue, AI pipeline, and media services | Yes |
| `shared/` | Canonical REST/WebSocket protocol schemas | Yes |
| `packaging/` | Release metadata, PyInstaller specs, and installer definitions | Yes |
| `tools/` | Project-level launch, release, update, and verification scripts | Yes |
| `tests/` | Project-level automated tests | Yes |
| `docs/` | Product, architecture, operations, and implementation documents | Yes |

`backend/tools/` is not a duplicate of the root `tools/` directory. It contains
backend-only model preparation and license-owner utilities. Root `tools/` owns
the whole-product development and release workflow.

### Local dependencies and runtime state

| Path | Responsibility | Safe to delete? |
| --- | --- | --- |
| `models/` | The only development/offline-release model source | Only if models can be downloaded again |
| `tools/ffmpeg/bin/` | Local FFmpeg and FFprobe runtime binaries | Only if they can be restored |
| `backend/data/` | Local databases and job/runtime state | No, unless local state may be reset |
| `desktop/config.json` | Machine-specific desktop settings | No, unless local settings may be reset |
| `.env` | Local runtime secrets and configuration | No |

### Generated directories

These paths are ignored by Git and may be removed whenever their outputs are no
longer needed:

- `.build_envs/`: current isolated release build environments; recreated by the release scripts.
- `.build_venv/`: legacy build environment; no current script uses it.
- `build/`: intermediate PyInstaller and packaging output.
- `dist/`: final release output; keep only when a built installer/archive is needed.
- `backend/build_assets/`: legacy/generated model staging; root `models/` is the source of truth.
- `.pytest_cache/`, `__pycache__/`, `.codegraph/`, and log directories: disposable caches and logs.

The temporary duplicate `backend/shared/` remains only because the documented
backend command runs from inside `backend/`. Until all launch and packaging
entry points run from the repository root, changes to protocol schemas must keep
`shared/protocol/schemas.py` and `backend/shared/protocol/schemas.py` identical.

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

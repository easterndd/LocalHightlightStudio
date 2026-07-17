# LocalHighlightStudio RUNBOOK

This runbook is maintained with the code. Update it whenever startup,
dependencies, environment variables, ports, model paths, or maintenance steps
change.

## 1. Project Info

| Item | Value |
|---|---|
| Project | LocalHighlightStudio |
| Purpose | Local AI highlight editing desktop app |
| Root | `E:\myProject\LocalHighlightStudio` |
| Desktop | PyQt6 app in `desktop/` |
| Backend | FastAPI app in `backend/` |
| Shared contracts | `shared/protocol/schemas.py` |
| Runtime | Local Windows desktop plus local FastAPI sidecar |

Reference docs:

- `docs/LICENSE_ACTIVATION.md`
- `docs/OUTPUT_ARTIFACTS.md`
- `docs/IMPLEMENTATION_STATUS.md`

## 2. Main Architecture

```mermaid
flowchart TB
    Desktop["PyQt6 desktop"] --> Backend["FastAPI 127.0.0.1:8765"]
    Backend --> Queue["Job queue"]
    Queue --> Pipeline["Local AI pipeline"]
    Pipeline --> FFmpeg["FFmpeg render/postprocess"]
    FFmpeg --> Output["MP4 + manifest.json"]
    Backend --> SQLite["SQLite"]
    Backend --> WS["WebSocket progress"]
    WS --> Desktop
```

Primary path:

1. Desktop starts or reuses the local backend.
2. Desktop calls `POST /api/jobs`.
3. Backend scans dramas and creates video tasks.
4. Backend processes selected episodes through local AI stages.
5. Backend renders clips, applies source-tail/external ending, output
   resolution, and watermark.
6. Desktop receives progress through `WS /api/ws/jobs/{job_id}`.

## 3. Start / Stop / Restart

Start backend manually:

```powershell
cd E:\myProject\LocalHighlightStudio
.\tools\start_backend.ps1
```

Equivalent command:

```powershell
cd E:\myProject\LocalHighlightStudio\backend
$env:LICENSE_DEV_SKIP = "on"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
```

Health check:

```powershell
Invoke-RestMethod http://127.0.0.1:8765/health
```

Run desktop:

```powershell
cd E:\myProject\LocalHighlightStudio\desktop
python main.py
```

Stop backend:

```powershell
Get-Process python | Where-Object { $_.Path -like "*python*" }
```

Then stop only the backend process you started. Do not kill unrelated Python
processes blindly.

## 4. Install / Update

Backend dependencies:

```powershell
cd E:\myProject\LocalHighlightStudio\backend
python -m pip install -r requirements.txt
```

Desktop dependencies:

```powershell
cd E:\myProject\LocalHighlightStudio\desktop
python -m pip install -r requirements.txt
```

Local model assets:

```powershell
cd E:\myProject\LocalHighlightStudio\backend
python tools\prepare_models.py
```

Windows release build:

```powershell
cd E:\myProject\LocalHighlightStudio
.\tools\package_release_directory.ps1
```

Reusable delivery entry points:

```powershell
# Complete offline directory
.\tools\package_release_directory.ps1

# Complete portable ZIP
.\tools\package_portable_zip.ps1

# Complete offline Setup EXE
.\tools\package_offline_installer.ps1
```

Each script builds the components by default. Add `-ReuseComponents` when the
component sources have not changed and only the delivery format needs to be
regenerated. Add `-RefreshEnvironments` after dependency changes,
`-CleanBuild` for a clean PyInstaller build, or `-DryRun` to inspect the
commands without modifying outputs. Missing isolated build environments are
prepared automatically.

The normal directory build produces `dist\LocalHighlightStudio\` with one
desktop entry executable and replaceable runtime components: `sidecar\`,
`models\`, `ffmpeg\`, `updater.exe`, and the manifest-managed runtime `.env`.
FFmpeg is stored only at the release root; it is not embedded into the sidecar
a second time. The model copy omits the CLIP `_cache` duplicate and non-runtime
examples/docs. ZIP and installer builds automatically update
`dist\SHA256SUMS.txt`.

For lower-level component-by-component maintenance, use the Python builder
directly:

```powershell
python tools\build_release.py build-desktop
python tools\build_release.py build-sidecar
python tools\build_release.py build-updater
```

See `packaging\README.md` for all wrapper parameters and output names. The
release does not append the multi-gigabyte payload to the desktop executable;
the Setup EXE is only the single-file delivery container for an installed,
componentized application directory.

### Component update workflow

The application version is `1.0.1`. Component updates follow the normal
version sequence and require the installed source component version to match
the update package exactly, for example `1.0.0 -> 1.0.1`.

The implementation is source-only until these commands are explicitly run:

```powershell
python tools\build_release.py build-desktop --clean-build
python tools\build_release.py build-sidecar --clean-build
python tools\build_release.py build-update-launcher --clean-build
python tools\build_release.py assemble --channel standard
python tools\build_release.py verify --channel standard
python tools\build_release.py update-bundle --channel standard --component all `
  --base-manifest D:\path\to\installed-1.0.0-manifest.json
```

The final command creates a user-facing ZIP only when invoked. It contains
`LocalHighlightStudio-Update.exe`, `update-bundle.json`, and version-locked
Desktop/Sidecar/updater component archives. The launcher locates the Inno Setup install
from the uninstall registry, refuses to update while the main application is
running, verifies size/SHA256/source versions, applies all components with its
embedded rollback engine, and restarts the application. New Desktop releases also expose `Help -> Check
for Updates`; configure `update_feed_url` in `packaging/release.json` or set
`LOCALHIGHLIGHTSTUDIO_UPDATE_FEED_URL` before building.

CodeGraph:

```powershell
cd E:\myProject\LocalHighlightStudio
& "$env:APPDATA\npm\codegraph.cmd" sync .
& "$env:APPDATA\npm\codegraph.cmd" status .
```

## 5. Smoke Checks

Run lightweight local checks:

```powershell
cd E:\myProject\LocalHighlightStudio
python tools\local_smoke_check.py
```

Expected output includes:

```text
AST_OK ...
BACKEND_IMPORTS_OK
SMOKE_OK
```

Backend health check:

```powershell
cd E:\myProject\LocalHighlightStudio
$env:LICENSE_DEV_SKIP='on'
$p = Start-Process -FilePath python -ArgumentList @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8765') -WorkingDirectory (Resolve-Path '.\backend') -WindowStyle Hidden -PassThru
try {
  Invoke-RestMethod http://127.0.0.1:8765/health
} finally {
  if ($p -and -not $p.HasExited) { Stop-Process -Id $p.Id -Force }
}
```

## 6. Configuration

Main backend config is stored through the FastAPI config service and shared
schemas.

Important fields:

| Field | Meaning |
|---|---|
| `pipeline_mode` | `ai` or `mock` |
| `episode_start` / `episode_end` | Inclusive episode window |
| `output_number` | Exact number of successful clips required for each drama; a shortfall fails that drama task |
| `clip_count_a` / `clip_count_b` / `clip_count_c` | Exact successful-output counts for duration buckets; sum must equal `output_number` |
| `deepseek_api_key` | Optional ranking key; local fallback is used if missing |
| `watermark_enabled` | Enable backend watermark postprocess |
| `watermark_template_id` | Selected HighLightEditor watermark template |
| `watermark_template_path` | Watermark template JSON path |
| `highlight_mode` | Ending/source-tail mode |
| `output_resolution_mode` | `source`, `preset`, or `custom` |
| `output_resolution_preset` | `360p`, `540p`, `720p`, `1080p` |
| `output_width` / `output_height` | Custom 9:16 size |

Highlight modes:

| Mode | Output order |
|---|---|
| `keep_source_tail_append_ending` | body -> source tail -> external ending |
| `trim_source_tail_append_ending` | body -> external ending |
| `keep_source_tail_only` | body -> source tail |
| `body_only_to_source_end` | body only |

## 7. External Services

| Service | Used For | Required |
|---|---|---|
| DeepSeek | Final highlight ranking | Optional |
| FFmpeg | Probe, concat, render, watermark, ending | Yes |
| SenseVoice | ASR | Needed for full AI mode |
| YOLO | Vision detection | Needed for full AI mode |
| CLIP | Semantic visual scoring | Needed for full AI mode |

No secret values should be written into this file.

## 8. Credentials

| Credential | Location | Notes |
|---|---|---|
| DeepSeek API key | Backend app config or local config file | Store only locally; do not commit |
| License/dev bypass | `LICENSE_DEV_SKIP=on` for local development | Development only |
| Activation generator | `backend/tools/generate_license.py` | License owner only; do not ship to customers |

Generate a customer activation code:

```powershell
cd E:\myProject\LocalHighlightStudio\backend
python tools\generate_license.py <MACHINE_ID> --edition pro
```

The backend verifies the code with `backend/app/core/license_crypto.py` and
stores the activation token through `backend/app/services/license_service.py`.

## 9. Logs And Data

Common locations:

| Path | Purpose |
|---|---|
| `backend/logs/` | Backend logs when file logging is writable |
| `backend/data/` | Backend runtime database/data if configured |
| Output drama folder | Rendered MP4 files and `manifest.json` |
| Output `job_summary.json` | Job-level delivery summary and per-drama output document list |
| Output `_source_tail/` | Generated source-tail assets |
| Output `_tail_outputs/` | Intermediate tail composition outputs |

If `backend/logs/app.log` is not writable, startup falls back to stdout logging
and emits `file_logging_disabled`. This is non-blocking.

## 10. Routine Maintenance

| Task | Command / Action | Frequency |
|---|---|---|
| Smoke check | `python tools\local_smoke_check.py` | Before handoff or release |
| Backend health | `Invoke-RestMethod http://127.0.0.1:8765/health` | After startup |
| CodeGraph sync | `codegraph sync .` | After code changes |
| Clean output temp folders | Remove `_source_tail`, `_tail_outputs`, `watermark_cache` inside output dirs | When output review is complete |
| Model asset check | `python backend\tools\prepare_models.py` | After moving machines or packaging |

## 11. Troubleshooting

| Symptom | Check / Fix |
|---|---|
| Desktop cannot create job | Start backend manually and check `/health` |
| WebSocket has no progress | Confirm job was created and backend queue worker is running |
| DeepSeek warning | Configure key or accept local ranking fallback |
| FFmpeg missing | Install FFmpeg or place `ffmpeg/bin` under `tools/ffmpeg/bin` |
| Watermark fails | Check `watermark_template_path`, image assets, and FFmpeg availability |
| `No module named back_project` / `front_project` | The legacy compatibility layer has been removed; update the caller to import from `desktop/core`, `desktop/ui`, or `backend/` |
| Source tail not appended | Check `manifest.json` for `source_tail_manifest`; verify `_source_tail` files exist |
| Output resolution fails | Use even 9:16 dimensions within supported range |
| File logging warning | Safe to ignore if stdout logging is visible |

## 12. Current Known Limits

- Source-tail boundary detection is heuristic and uses the last few seconds of
  each episode from the concat video.
- Full desktop runtime verification requires PyQt6 installed on the machine.
- Full AI mode requires model assets and FFmpeg.
- Current workspace is not a valid Git repo even though a `.git` directory name
  exists.

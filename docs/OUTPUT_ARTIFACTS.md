# Output Artifacts

This document describes the files created after a successful highlight job.

## Root Layout

```text
<output_root>/
  job_summary.json
  <drama_name>/
    manifest.json
    YYYYMMDD-<drama_name>-剧情说明.txt
    素代-GZXY-<drama_name>-原片-<MMDD>-<user>-<RAND>-接<Z>.mp4
    _concat_<drama_name>.mp4
    _source_tail/
      source_tail_manifest.json
      episode_001_tail.mp4
    _tail_outputs/
```

## job_summary.json

Written by `backend/app/services/pipeline_service.py` when the job finishes.

Important fields:

| Field | Meaning |
|---|---|
| `job_id` | Backend job ID |
| `output_root` | Root output directory |
| `done` / `failed` / `skipped` | Job counters |
| `pipeline` | `ai` or `mock` |
| `failures` | Failed drama/task details |
| `outputs` | Per-drama output document list |
| `completed_at` | UTC completion time |

Each `outputs[]` item includes:

- `drama_name`
- `output_dir`
- `manifest_path`
- `description_files`
- `video_files`
- `clip_count`
- `source_tail_count`

## manifest.json

Written inside each drama output directory.

Important fields:

| Field | Meaning |
|---|---|
| `source` | Concat source video path |
| `drama_name` | Drama name |
| `episode_time_map` | Episode start/end mapping in concat video |
| `source_tail_manifest` | Generated source-tail assets |
| `clips` | Ranked highlight candidate metadata |
| `assets` | Final rendered output assets |

## 剧情说明 TXT

The drama description text file is intended for manual review and delivery. It
summarizes:

- included episode numbers
- output filename
- duration
- hook type
- narrative role
- highlight score
- selection rationale
- cross-video story relation

## Video File Naming

Rendered MP4 files use:

```text
素代-GZXY-{drama_name}-原片-{MMDD}-{user_name}-{RAND4}-接{Z}.mp4
```

Where:

- `MMDD` is the current month/day.
- `user_name` comes from the job request or app config.
- `RAND4` avoids overwriting and helps trace materials.
- `Z = max(included episode numbers) + 1`; fallback is `1`.

## Postprocess Order

1. Render highlight body.
2. Apply source-tail and/or external ending according to `highlight_mode`.
3. Apply output resolution.
4. Apply watermark template.
5. Keep the final file at the original `output_path`.

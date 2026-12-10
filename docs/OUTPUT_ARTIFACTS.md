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
| `planned_clips` / `rendered_clips` | Requested exact count and actual output count |
| `shortfall_clips` | Count still missing after candidate expansion and retries |
| `outputs` | Per-drama output document list |
| `completed_at` | UTC completion time |

Each `outputs[]` item includes:

- `drama_name`
- `output_dir`
- `manifest_path`
- `description_files`
- `video_files`
- `clip_count`
- `output_shortfall_count`
- `output_shortfall_reason`
- `output_warnings`
- `source_tail_count`

## manifest.json

Written inside each drama output directory.

Important fields:

| Field | Meaning |
|---|---|
| `source` | Concat source video path |
| `drama_name` | Drama name |
| `user_name` | Filename identifier captured when the job was created |
| `final_video_bitrate_kbps` | User-selected final delivery video bitrate |
| `episode_time_map` | Episode start/end mapping in concat video |
| `source_tail_manifest` | Generated source-tail assets |
| `clips` | Ranked highlight candidate metadata |
| `assets` | Final rendered output assets |
| `clip_results[].bitrate` | FFprobe target, allowed range, actual bitrate and validation status |
| `output_count_satisfied` | Whether actual output reached the configured exact count |
| `output_shortfall_count` | Difference between configured and actual output counts |
| `output_shortfall_reason` | User-facing explanation for the shortfall |
| `output_warnings` | Structured non-fatal output-count warnings |

A drama that delivers some clips reports a count warning when it falls short of
the requested count. The desktop shows the configured count, actual count,
missing count, and recorded reason. A drama that delivers zero clips is marked
`failed`, emits `video_failed`, and contributes to the job's failure count.
The output manifest and job summary retain the shortfall and the failure reason.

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
- `RAND4` is a four-letter uppercase random code.
- `Z = max(included episode numbers) + 1`; fallback is `1`.
- The desktop output card previews this format in real time while the user edits
  the filename identifier. The preview uses placeholder drama/random/episode
  values; the final backend filename uses the actual job values.

## Postprocess Order

1. Render highlight body.
2. Apply source-tail and/or external ending according to `highlight_mode`.
3. Apply output resolution.
4. Apply the watermark template and encode the complete video with the
   job-snapshot `final_video_bitrate_kbps`.
5. Run FFprobe and require the measured video bitrate to be within ±10% of the
   requested target.
6. Keep the validated final file at the original `output_path`.

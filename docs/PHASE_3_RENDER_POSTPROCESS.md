# Phase 3 Render Postprocess

Status: partially implemented.

The render node now has a real postprocess hook after each highlight clip is
rendered and before the output is recorded in the manifest.

## Implemented

- Added compatibility helpers required by the migrated HighLightEditor media
  modules:
  - `backend/app/media/config.py`
  - `backend/app/media/media_probe.py`
  - `backend/app/media/video_commands.py`
  - `backend/app/media/bitrate_policy.py`
  - `backend/app/media/video_cut.py`
  - `backend/app/media/utils.py`
- `backend/app/pipeline/nodes.py` applies configured output resolution through
  `backend/app/media/output_resolution.py`.
- `backend/app/pipeline/nodes.py` applies HighLightEditor watermark templates
  through `backend/app/media/watermark_renderer.py`.
- `backend/app/pipeline/nodes.py` derives source-tail assets from the concat
  video plus `episode_time_map`, then appends them through
  `backend/app/media/tail_service.py`.

## Processing Order

1. Render the clip with the existing local AI pipeline output renderer.
2. If `highlight_mode` requires source-tail retention, append the matching
   episode tail through `tail_service.add_ending_with_plan(...)`.
3. If `output_resolution_mode` is not `source`, rewrite the clip to the target
   portrait size.
4. If `watermark_enabled` is true, apply the selected watermark template.
5. Keep the same final `output_path` so database rows and manifest assets remain
   compatible.

## Notes

The first source-tail implementation uses a conservative local heuristic: for
each episode in `episode_time_map`, cut the last few seconds from the concat
video and store it under `_source_tail`. This gives the new FastAPI pipeline the
same user-facing source-tail behavior without reintroducing the old Coze task
chain.

The later production upgrade should replace this heuristic with model-backed
tail boundary detection and richer `source_tail_manifest.json` confidence data.

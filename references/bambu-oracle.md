# Bambu Oracle MCP

> **Optional companion, not part of this repository.** `bambu-oracle` is a
> separate MCP server distributed on its own and may not be available in your
> setup. The `brickprint` skill works without it through the `brickprint` CLI
> alone (`verify`, `profiles`, ...). Read this file only if your agent has the
> `bambu_*` tools.

`bambu-oracle` wraps the installed Bambu Studio CLI and `brickprint verify` as
structured MCP tools. Prefer them over ad-hoc `python3` scripts after a
`brickprint build`, and rely on each tool's MCP JSON schema for exact
parameters.

**Important:** Always pass **absolute paths** for every file and directory
argument. Global stdio MCP servers resolve relative paths against the server
process CWD, which may not be your workspace.

## Recommended workflow

1. `bambu_project` — inspect plates, settings, sibling reports, and warnings without slicing.
2. `bambu_slice` — cached per-plate slice for print time, filament grams, layers, and warnings.
3. `bambu_preview` — extract embedded thumbnails or render 512×512 PNGs, then **open and inspect the returned PNGs via `read_file`** to verify layout, orientation, and bed clearance.
4. `bambu_verify` — authoritative pass/fail print-readiness check before telling the user a project is ready.

## Behavioral & caching semantics

- **`bambu_doctor`:** Checks the Bambu CLI, stock profile tree, brickprint launcher, RE evidence files (`check_rea`), Oracle cache size by category, and read-only brickprint leftover work dirs (`platecheck_*`, `probe_*`, `final_*`, `brickprint_verify_*`). Call first on tool failures.
- **`bambu_project`:** Read-only inspection of printer/process/filament settings, `different_settings_to_system`, per-plate object/part/triangle counts, extruders, colours, thumbnail status, sibling `_plates.csv`/`_report.json`/`_verify.json` summaries, cached slice info, and warnings (`missing_lots`, `oversized_lots`, `bad_plates`, `floating_verified`, missing thumbnails, mixed filaments).
- **`bambu_slice`:** Runs `BambuStudio --slice ... --outputdir ...` and parses `result.json` + G-code headers.
  - Cached under `~/Library/Caches/bambu-oracle/slices/` (Linux: `~/.cache/bambu-oracle/slices/`) keyed by source SHA-256, `--no-check`, and Bambu version. Only successful slices whose G-code still exists are served; failed runs are never cached.
  - Subset requests (`plates="1,3-5"`) reuse an earlier all-plates slice or cached subsets without invoking Bambu. On partial misses, `slice_plan` slices only uncached plates (or one all-plates run when cheaper; a 1-plate request never triggers an all-plates run). `refresh=true` re-slices only the requested plates.
  - Keep `render=false` (default) for speed; set `render=true` only when PNGs are also needed.
- **`bambu_preview`:** When `camera_view=0` and `refresh=false`, extracts embedded `Metadata/plate_N.png` thumbnails if all requested plates have them. Otherwise reuses cached renders or runs `--export-png` (`--export-png N` for single plates, `--export-png 0` in a staging dir for larger subsets so only requested plates are returned or copied to `output_dir`).
- **`bambu_verify`:** Runs `brickprint verify` and returns compact pass/fail summaries plus the full JSON report path. Cached by source SHA, arguments, Bambu version, brickprint code/profiles, and sibling report. Real `FAIL` verdicts are served from cache while slicer infrastructure failures are re-run.
- **`bambu_profiles`:** `list` covers stock Bambu presets, bundled brickprint recipes, and `~/.config/brickprint/profiles/`; `show` and `diff` resolve `inherits` + `include` + brickprint `base_*`/`overrides`; `search` matches preset names/descriptions and setting keys; `effective` runs `--export-settings` and reports flattened effective settings plus `changed_from_project`.
- **`bambu_export`:** Normalises a 3MF through Bambu Studio, passing a basename against `--outputdir` to avoid Bambu's absolute-path quirk. Cached by source SHA, Bambu version, `minify`, and `name` (copied into `output_dir` when given). Refuses to overwrite its own source file.
- **`bambu_gcode`:** Reads header stats and effective `CONFIG_BLOCK` from any Bambu G-code file.
- **`bambu_re`:** Returns reverse-engineered Bambu Studio CLI/3MF/result/warnings/profiles/quirks notes and evidence paths.

## Notes

- The CLI works while Bambu Studio's GUI is open. Do not ask the user to close it.
- The Oracle is stdlib-only Python (no Blender or numpy required).
- `bambu_slice` reports what one slice saw; because Bambu's floating check is non-deterministic, `bambu_verify` is the stronger print-readiness check.
- The Oracle never edits the source 3MF; `bambu_export` and `bambu_slice` write into the Oracle cache (or an explicit `output_dir`).

# DB_vpy — MODIS-Aqua ocean color pipeline (Gulf of Mexico)

Python + OCSSW replacement for the IMaRS dashboard ocean color processing.
Scope: **MODIS-Aqua, Gulf of Mexico (GOM) only** while the design is tested;
other sensors (PACE, VIIRS, OLCI) come later.

Status (2026-12-15):
- Daily L3 (`moda/make_daily_l3.py`): full record 2002-07-04 to 2026-12-12
  built; all L2 on NASA's current processing (R2022.0.3 reprocessing of
  mid-2021+ applied 2026-12-11); 3,201 missing edge-of-box granules
  downloaded 2026-12-14, affected days being rebuilt.
- Climatologies + clim/anom layers (`moda/make_climatology.py`,
  `moda/add_anomalies.py`): written and tested; run after the rebuild.
- VIIRS-SNPP: L2 only (mirrored locally; reprocessing/gap check next). No L3.
- Not yet written: download stage for new days, composites, time series,
  nightly driver/email. Nothing here runs in cron yet. The operational system is still the
MATLAB flow in `~/DB_files/DB_v24` (see "Ground rules").

Contact: Dan Otis (USF IMaRS).

---

## 1. What the pipeline does

| # | Stage | Summary |
|---|---|---|
| 1 | Download | OB.DAAC L2 OC granules via NASA CMR (bounding-box search). Final (science-quality) files when available, NRT for the recent ~6 months. |
| 2 | Regrid (daily L3) | OCSSW `l2bin` → `l3mapgen`, 1-km plate carrée over the GOM box. One file per day with products + `STRAYLIGHT_MASK` + clim/anom layers. |
| 3 | Time series | Daily per-location statistics at the dashboard sites (points: 3×3 box; polygons: pixels inside). |
| 4 | Climatologies | 8-day (46 per year) and monthly, base period 2003–2022. |
| 5 | Composites | 8-day and monthly means with climatology and anomaly layers. |

Automation: one nightly entry point that rebuilds only what changed (new or
upgraded L2 granules → affected days → affected composite windows and
time-series dates), plus the daily status email (section 7).

---

## 2. Ground rules

- **`~/DB_files/DB_v24` (MATLAB) is the operational system.** Never modify or
  delete anything in it, and never write into its output directories.
- **L2 inputs are shared** with the MATLAB flow:
  `/srv/pgs/rois2/gom/L2_MODA_r2022/{OC,SST4,IOP}`. The new code only reads
  there; it never deletes or renames a file it did not download itself.
- **Legacy outputs keep running for comparison** (`L3_1D_MODA`,
  `MEAN_7D_MODA`, `MEAN_MO_MODA`, `MEAN_1D_MODA`, …). The new pipeline never
  writes to them.
- **New outputs go only to `_v2` directories** under `/srv/pgs/rois2/gom/`.
  Every delete in the new code refuses to run outside a `_v2` path.
  (Reason: the earlier Python attempt deleted the legacy monthly files in
  `MEAN_MO_MODA/OC` with a `MODA_*.nc` wildcard.)
- **Nothing on the root filesystem** (no `/tmp` work dirs). Scratch lives
  on `/mnt/bay2`.
- **Processing never depends on `/srv/pgs`** (decided 2026-12-08). It is a
  remote CIFS share ("pretty good storage", another campus) that has failed
  before; on 2026-12-08 ~01:50 UTC it dropped out for a few minutes. Inputs
  are read from a local mirror, outputs are written to local disks, and
  `/srv/pgs` receives copies whenever it is reachable.
- **Write-once outputs:** each file is written to `<name>.part` and renamed
  into place, so readers (ERDDAP rsync) never see half-written files. netCDF
  files are never edited in place.
- The old Python code from Nov–Dec 2026 was never used in production and is
  being replaced; a snapshot is on the local git branch
  `legacy-pipeline-snapshot`.

---

## 3. Processing decisions (and why)

All decided 2026-12-07 from the pilot in section 5.

### 3.1 Flag mask: legacy `LAND,CLDICE,HIGLINT`
Priority is **coverage in coastal areas**. NASA's standard l2bin mask adds 14
flags; on the test days only these matter for pixels the legacy mask keeps:

| Flag | Removes | Notes |
|---|---|---|
| HISATZEN | ~5.6% | swath edges; chlorophyll values normal → over-masking |
| COCCOLITH | ~2.3% | fires on turbid plumes and shallow banks (median chl ~1.1) |
| ATMWARN / MAXAERITER | ~0.06% | concentrated in Lake Okeechobee, Big Bend/Apalachee Bay, Lake Pontchartrain, Galveston Bay, where high chl is often real |
| all others | 0% | those pixels already have no chlorophyll value |

None of these is added. Same mask as the MATLAB products, so old/new
differences come only from the binning method and NASA's final data.

### 3.2 Straylight: keep the data, flag it (3-level mask)
- Daily product bands keep straylight-affected pixels.
- `STRAYLIGHT_MASK` is a band in every daily file. It is **not a standard
  NASA product**, so its full definition is written into each file
  (variable attributes `comment`, `method`, `recommended_use`; global
  `straylight_mask_note`). Levels:
  - 0 = clean: no STRAYLIGHT-flagged L2 pixel contributed
  - 1 = mixed: clean and straylight pixels contributed (value differs from
    the clean-only value)
  - 2 = straylight only: no clean value exists
  - -1 = no data
- Built from an extra l2bin pass (chlor_a) with STRAYLIGHT added to the mask,
  compared cell by cell with the main pass.
- Why 3 levels (decided 2026-12-07 evening): the legacy definition "1 if any
  straylight pixel contributed" came from gpt nearest-neighbour, where each
  cell took one pixel. With area weighting each cell averages several
  overlapping pixels, and "any" flagged **63%** of valid cells on 2012-06-14
  (legacy file: 38%). Level 2 alone flags **38%**, matching legacy.
- **Derived products exclude level 2 by default** (8-day and monthly
  composites, climatologies, anomalies, location time series). Level 1 is
  kept unless a later decision changes that; the dailies never need
  rebuilding for that choice.

### 3.3 Binning: `l2bin` with `area_weighting=3`
A MODIS pixel is ~1×1 km at nadir but up to ~2×5 km at the swath edges.
Plain l2bin (mode 0, NASA's standard) puts each pixel only in the 1-km bin
under its centre, which leaves striped gaps at the swath edges. Mode 3 spreads
each pixel over its exact footprint polygon, weighted by overlap area.
- Solid coverage like the legacy product, with no bias (median log10 vs NASA
  official ≤ 0.0006).
- Legacy gpt used `Mosaic`, `resampling = Nearest` (each output cell takes
  the nearest L2 pixel): full coverage but blocky. Mode 3 is the closest
  l2bin equivalent, averaging overlapping pixels instead of picking one.
- Cost: ~3 min per pass per day (mode 2: ~9 s, but bleeds past coasts and
  cloud edges).
- **Products are binned in two passes:** l2bin drops a pixel from every
  product of a pass when some of them are invalid. Binning chlor_a together
  with nflh/Rrs_547 lost 0.8% of chlor_a cells on 2012-06-14 (678,655 vs
  683,915). Pass "main" = chlor_a, Kd_490, Rrs_667, par; pass "flh" = nflh,
  Rrs_547. With the straylight pass: 3 passes, ~8 min per day.

### 3.4 Software: OCSSW 8.2.3 (`/srv/yin/dotis/ocssw_pace`, tag V2026.6)
`area_weighting` fails in `/opt/ocssw` (7.0.3) on the OBPG-cut `.x` L2
files ("Can not do area weighting ... line=<last line>"). The MODIS-Aqua
bundle was added to the 8.2.3 install on 2026-12-07 (the installer's final
`update_luts` step errors; irrelevant here, it only matters for L1→L2).
`/opt/ocssw` is left untouched.

```bash
export OCSSWROOT=/srv/yin/dotis/ocssw_pace
export OCDATAROOT=$OCSSWROOT/share      # no OCSSW_bash.env in 8.x
$OCSSWROOT/bin/l2bin par=...
```

### 3.5 Products, means, anomalies
- Daily bands: `chlor_a, Kd_490, Rrs_667, nflh, par, ABI, STRAYLIGHT_MASK`
  (ABI = nflh / (1 + (Rrs_547 − 0.0015) × 80), Hu & Feng 2016).
- **chlor_a and Kd_490 means are geometric** (log10 space) everywhere:
  composites, climatologies, time-series spatial means (user: chlor_a
  2026-12-07, Kd_490 2026-12-15; both are log-normally distributed). Other
  products: arithmetic. Set once in `config.GEOMETRIC_BANDS`.
- **Climatology and anomaly layers in every L3 file** (daily, 8-day,
  monthly; user, 2026-12-15): `<var>_clim`, `<var>_anom` for each product
  (chlor_a, Kd_490, Rrs_667, nflh, par, ABI). Two climatology sets only
  (user, 2026-12-11): **8-day** (fixed day-of-year bins 1–8, 9–16, …,
  361–366) for daily and 8-day files, and **monthly** for monthly files.
  Details and file names: section 6c.
- chlor_a has two anomaly bands: `chlor_a_anom` (difference, mg m⁻³,
  legacy-compatible) and `chlor_a_anom_log` (log10(chl / chl_clim); +0.3 ≈ 2×,
  −0.3 ≈ ½). Other products: difference only (nflh and ABI can be negative).
- Climatology method: per-year means per window first, then the mean of the
  years, so every year counts equally. Base period 2003–2022. Straylight
  level 2 excluded from the climatology.
- The added layers are stored to 3 significant digits (rounding ≤ 0.05%);
  even so a daily file grows from ~5 MB to ~27 MB (the clim layers are
  dense full-grid fields).

### 3.6 SST4 (night 4-µm SST) — decided 2026-12-15
- Night granules only (`l2bin night=1`; daytime files skipped), quality
  `qual_sst4` 0–1 (best + good; the legacy SNAP mosaic also used
  `qual_sst4 < 2`), `flaguse=LAND`, same 1-km grid as OC.
- `area_weighting=2` (approximate footprint), not 3 as for OC: tested on
  2026-12-14, same coverage as 3, median |diff| 0.005 °C (99th pct 0.14 °C),
  ~13 s per day instead of ~10 min. Mode 0 leaves ~25% of cells empty.
- Day = UTC date of the granules (Gulf night passes ~07–11 UTC, i.e. the
  local night ending on that date), as in the legacy files.
- NASA SST4 is still R2019.0 (no reprocessing to chase); collection
  `MODISA_L2_SST4` is on OB_DAAC (C1615905764-OB_DAAC), not OB_CLOUD.
- Files outside the box are skipped: the shared SST4 folder holds ~300
  dateline-crossing Pacific granules (2025–2026) from a 2026-11 download.
- Built newest-first (2025–2026 first: needed by another project), then
  back to 2002. Clim/anom layers follow once 2003–2022 is built.
- Code: `moda/make_daily_sst4.py`; L2 via `--sensor moda_sst4` in
  `sync_l2_local.py` / `update_l2_reprocessed.py`.

### 3.6b VIIRS-SNPP ocean color dailies — decided 2026-12-15
- `make_daily_l3.py --sensor vsnpp` (profile `config.OC_DAILY["vsnpp"]`):
  same flag mask, straylight passes/mask and 1-km grid as MODIS.
- Bands: chlor_a, Kd_490, Rrs_671, par, STRAYLIGHT_MASK. VIIRS has no nflh,
  so no flh pass and no ABI (user, 2026-12-13).
- `area_weighting=2` (user, 2026-12-15): aw=3 took 854 s vs 25 s per pass
  at VIIRS's 750-m pixels; aw=2 differs by median 0.12% (chlor_a), 0% (Kd_490,
  par), 2e-6 sr⁻¹ (Rrs_671), same coverage. MODIS OC keeps aw=3.
- Files `V<yyyymmdd>_GOM_OC_1D.nc` in the `*_snpp_v2` folders the earlier
  Python attempt used (same names; overwritten as days are rebuilt).
- L2: NASA finals R2022.0.3 for 2025–2026 (current). 2022–2024 local files
  are older (2,734 granules to replace when that period is built). The
  subscription folder ends 2026-08-31; later days come from NASA downloads
  (`update_l2_reprocessed.py --sensor vsnpp --fill-missing`, then `--nrt`
  for the days NASA has not finalised yet).
- Built newest-first from 2026-12 (2025–2026 first, for another project).

### 3.7 Rebuild rules
- Each daily file records its input granule list. A day is rebuilt when that
  list changes (NRT → final, late-arriving granules).
- A composite window is rebuilt when any of its days changes.
- NRT files are removed only after the day has been rebuilt from finals, and
  only NRT files this pipeline downloaded.

---

## 4. Directory layout

| Path | Content | Owner |
|---|---|---|
| `/srv/yin/dotis/DB_files/DB_vpy/` | code (`moda/`), docs, logs (`work/logs/`) | new |
| `/mnt/bay3/gom/L2_moda_local/{r2022_OC,sub}` | local mirror of the shared L2 inputs (add-only; `moda/sync_l2_local.py`); processing reads only this | new |
| `/mnt/bay4/gom/L3_1D_moda_v2/OC/` | **local master** of the new dailies | new |
| `/mnt/bay2/scratch_moda_v2/` | SSD scratch for l2bin/l3mapgen (per-day dirs, removed after; failed days kept as `failed_A<date>`) | new |
| `/mnt/bay3/gom/L3_1D_moda_v2/OC/` | SSD working copy of the new dailies (fast reads for clim/composites) | new |
| `/mnt/bay3/gom/state_moda_v2/daily/` | one JSON per day: inputs, status, pixel counts, run time | new |
| `/mnt/bay4/pgs_backup/` | planned backup mirror of `/srv/pgs/rois2/gom` (incl. legacy) | planned |
| `/srv/pgs/rois2/gom/L2_MODA_r2022/OC/` | L2 inputs (shared, read-only for new code) | shared |
| `/srv/pgs/rois2/gom/L3_1D_moda_v2/OC/` | published copy of the new daily L3 (`moda/publish_pgs.py` catches up after outages; old-py files of the same name are overwritten as days are rebuilt) | new |
| `/mnt/bay3/gom/L2_moda_sst4_local/{r2022_SST4,sub}` | local mirror of the MODIS-Aqua SST4 L2 (only `*.L2.SST4*`) | new |
| `/mnt/bay4/gom/L3_1D_moda_v2/SST4/`, `/mnt/bay3/gom/L3_1D_moda_v2/SST4/` | night SST4 dailies `A<yyyymmdd>_GOM_SST4_1D.nc` (master, SSD copy); state in `/mnt/bay3/gom/state_moda_v2/daily_sst4/` | new |
| `/srv/pgs/rois2/gom/L3_1D_moda_v2/SST4/` | published copy of the SST4 dailies | new |
| `seashell:/mnt/sdb/moda_sst4_1d_gom/` | ERDDAP copy of the SST4 dailies (section 6e) | new |
| `/mnt/bay3/gom/L2_vsnpp_local/{r2022_OC,sub}` | local copy of the VIIRS-SNPP L2 OC files (+ NASA finals/NRT downloaded by `update_l2_reprocessed.py`) | new |
| `/mnt/bay4/gom/L3_1D_snpp_v2/OC/`, `/mnt/bay3/gom/L3_1D_snpp_v2/OC/`, `/srv/pgs/rois2/gom/L3_1D_snpp_v2/OC/` | VIIRS-SNPP dailies (master, SSD copy, published); state in `/mnt/bay3/gom/state_snpp_v2/daily/` | new |
| `/mnt/bay4/gom/L2_superseded/`, `L2_superseded_vsnpp/` | old L2 versions replaced by `update_l2_reprocessed.py` (backup) | new |
| `/mnt/bay4/gom/L3_CLIM_moda_v2/OC/` | **local master** of the climatologies (58 files, section 6c) | new |
| `/mnt/bay3/gom/L3_CLIM_moda_v2/OC/` | SSD working copy of the climatologies (read by `add_anomalies.py`) | new |
| `/srv/pgs/rois2/gom/L3_CLIM_moda_v2/OC/` | published copy of the climatologies | new |
| `/srv/pgs/rois2/gom/MEAN_8D_moda_v2/OC/`, `MEAN_MO_moda_v2/OC/` | new composites | new |
| `/srv/pgs/rois2/gom/PILOT_moda_v2/` | pilot outputs (section 5) | new |
| `/srv/pgs/rois2/gom/L3_1D_MODA/`, `MEAN_*_MODA/`, `csv_ts_data/` | legacy MATLAB outputs | MATLAB, do not touch |

---

## 5. Pilot (2026-12-07)

Test days: 2003-06-12, 2012-06-14, 2020-06-10, 2025-06-05. Code in `pilot/`,
outputs in `/srv/pgs/rois2/gom/PILOT_moda_v2/`. Run with `/usr/bin/python3`
(has netCDF4 + matplotlib; the conda python does not).

| Script | What it does | Output |
|---|---|---|
| `pilot/mask_pilot.py` | bins each day with legacy mask (A), NASA mask minus STRAYLIGHT (B), and NASA full mask (S, for the straylight layer); compares to the legacy MATLAB file | `mask/<date>/*.png`, `mask/mask_pilot_summary.csv` |
| `pilot/flag_attribution.py` | per-flag share of legacy-valid L2 pixels each extra flag would remove | `mask/flag_attribution.csv` |
| `pilot/compare_legacy.py` | new daily L3 vs legacy gpt files (chlor_a, Kd_490, Rrs_667, ABI) and vs NASA official daily FLH 4 km (nflh: the legacy gpt graph uses nflh only to compute ABI and writes no nflh band); all pixels and straylight-clean pixels | `legacy_compare/days/*.png`, `compare_summary.csv`, `pooled_scatter.png` |
| `pilot/official_compare.py` | downloads NASA's official daily L3m 4-km chlor_a; compares a replica of NASA's setup and our candidate setup | `official/*.png`, `official/official_compare.csv` |

```bash
cd /srv/yin/dotis/DB_files/DB_vpy/pilot
/usr/bin/python3 mask_pilot.py --dates 2003-06-12 2012-06-14 2020-06-10 2025-06-05
/usr/bin/python3 flag_attribution.py --dates 2003-06-12 2012-06-14 2020-06-10 2025-06-05
/usr/bin/python3 official_compare.py
/usr/bin/python3 compare_legacy.py --max-dates 30      # sample of rebuilt days
```

Note: `mask_pilot.py` and `official_compare.py` were written before the final
decisions. `mask_pilot.py` uses `/opt/ocssw` without area weighting;
`official_compare.py`'s candidate is mask C + mode 2 via a temporary data
folder that has since been deleted (point `NEW_DATA` at
`$OCSSWROOT/share` to re-run it).

Key results:
- Our l2bin replica of NASA's setup matches the official daily L3: coverage
  0.998–1.003×, ~99% of cells within 1%, median difference 0.0.
- Candidate setup vs official: no bias (median log10 ≤ 0.0006), 1.29–1.61×
  the coverage.
- Values on shared pixels are identical across masks; the mask only changes
  which pixels survive.
- Legacy MATLAB files store no-data as **0.0**, not NaN; treat 0 as missing
  when reading them.
- Legacy 2025 files were built from NRT L2 (new values ~8% lower, median
  log10 +0.03).

---

## 6. Stage 2: daily L3 (`moda/make_daily_l3.py`)

Settings live in `moda/config.py`. Inputs: the local mirror of the shared L2
archive `L2_MODA_r2022/OC` and MATLAB's subscription folder `L2_MODA_sub`,
one file per granule (final > `.x` > NRT). Each input is test-opened first;
unreadable files (e.g. truncated subscription downloads, such as two
2026-05-30 NRT files) are skipped and listed as `bad_inputs` in the day's
state JSON. Output: bay3 (working copy) + bay4 (master), then a best-effort
copy to `/srv/pgs` (a failure there does not fail the day).

```bash
/usr/bin/python3 moda/sync_l2_local.py    # refresh local L2 mirror (skips if pgs down)
/usr/bin/python3 moda/publish_pgs.py      # copy outputs to /srv/pgs (catch-up)
```

```bash
cd /srv/yin/dotis/DB_files/DB_vpy
/usr/bin/python3 moda/make_daily_l3.py --dates 2025-06-05            # one day
/usr/bin/python3 moda/make_daily_l3.py --start 2026-11-01 --end 2026-11-30 --workers 16
```
- Skips a day whose input list is unchanged; rebuilds it when the list
  changes; `--force` rebuilds anyway. A lock prevents two runs at once.
- Refuses to start if `/srv/pgs`, `/mnt/bay2` or `/mnt/bay3` is not mounted.
- Progress: `work/logs/daily_l3_<date>.log`, per-day JSON in
  `/mnt/bay3/gom/state_moda_v2/daily/`.
- Backfill: run 1 (2026-12-07 21:31 ET, 16 workers, inputs read from
  `/srv/pgs`) built 2026-12-06 back to 2023-02-06, then was paused
  2026-12-08 to switch to local disks. Run 2 (2026-12-08 14:24 UTC, 24
  workers, `nice 10`, oldest first, 2002-07-04 to 2023-02-06), log
  `work/logs/daily_l3_backfill_20261208.out`. Use at most ~24 of the 40
  cores: the server is shared. A final pass over the full range afterwards
  retries the failed days (6 in run 1: 5 pgs outage, 1 corrupt input).
- Later runs: run 3 (2026-12-11) catch-up and failed-day retries; the
  2021-06..2025-06 rebuild after the L2 reprocessing update (2026-12-11/12,
  1,414 days); the edge-granule gap-fill rebuild (2026-12-14, ~2,985 days).
- `make_daily_l3.py` writes dailies **without** clim/anom layers;
  `add_anomalies.py` must run after it (section 6c).
- 2020-09-02 style days (valid chlor_a, no valid nflh) are written with
  all-fill nflh/ABI and a global `empty_bin_passes` attribute.

## 6b. L2 inputs: reprocessing check and gap fill (`moda/update_l2_reprocessed.py`)

NASA reprocesses L2 now and then (MODIS-Aqua mid-2021+ was reprocessed to
R2022.0.3 in 2026-07; our copies were R2022.0.1/0.2, and nflh differed by up
to −40% from NASA). The script compares every local granule with NASA's
catalog (CMR, collection per sensor in `config.SENSORS`):
- **Outdated**: CMR's newest entry was produced >90 days after the local
  file's `date_created`, or the local file is NRT and a final exists. The
  current granule is downloaded, checked (HDF5 signature, opens, has
  chlor_a), and a download with the same `processing_version` is discarded.
- **Missing** (`--fill-missing`): daytime granules NASA lists in the box that
  we never had. For MODIS-Aqua these were 3,201 edge-of-box granules (the
  old subscription cut-outs skipped swaths with only a sliver in the box).
- Old files are **moved** to `/mnt/bay4/gom/L2_superseded*/` (never
  deleted); `--pgs` also updates the shared folder on `/srv/pgs` (old files
  there removed only after a same-size backup is confirmed; queued if pgs
  is down). Retired names go to `work/l2_update/superseded*.txt`, which
  `sync_l2_local.py` excludes. Every action: `work/l2_update/actions*.csv`.
- Days whose inputs changed are rebuilt by `make_daily_l3.py` (input list
  changes are detected; same-name replacements need `--force` with the dates
  in `work/l2_update/changed_days*.txt`).
- Real outages (NASA has no daytime granules): 2002-07-30→08-06,
  2002-09-12, 2007-12-02, 2022-03-31→04-16, 2024-10-11.

```bash
/usr/bin/python3 moda/update_l2_reprocessed.py --start 2021-01-01 --end 2025-12-31 --dry-run
/usr/bin/python3 moda/update_l2_reprocessed.py --start 2002-07-04 --end 2026-12-12 --fill-missing --workers 4
/usr/bin/python3 moda/update_l2_reprocessed.py --sensor vsnpp --start 2012-01-01 --end 2026-12-12 --dry-run --fill-missing
/usr/bin/python3 moda/sync_l2_local.py --sensor vsnpp      # VIIRS-SNPP L2 OC mirror
```
The legacy MATLAB fetching and the OB.DAAC subscriptions will be dropped;
the download stage (6d) takes over, reusing this logic.

## 6c. Climatologies and clim/anom layers

**Climatologies** (`moda/make_climatology.py`), built from the daily files:

| Set | Bins | File name | Used by |
|---|---|---|---|
| 8-day | 46 fixed DOY bins (1–8, …, 353–360, 361–366) | `GOM_MODA_OC_CLIM_8D_D<ddd>-<ddd>_2003-2022.nc` | daily and 8-day files |
| monthly | 12 calendar months | `GOM_MODA_OC_CLIM_MO_M<mm>_2003-2022.nc` | monthly files |

- Per pixel and year: mean of that year's daily values in the bin
  (geometric for chlor_a and Kd_490); then the mean of the yearly means.
  Base period 2003–2022 (`config.CLIM_BASE`). Straylight level 2 excluded.
  Mean set to fill where fewer than 3 years had data (`CLIM_MIN_YEARS`).
- Variables per product `<b>`: `<b>` (mean), `<b>_sd` (interannual SD of the
  yearly means; log10 units for chlor_a/Kd_490), `<b>_nyears`, `<b>_ndays`.
  Global attributes record the method, base period, years used and inputs.
- Written to bay3, copied to the bay4 master and `/srv/pgs` (paths in
  section 4). Existing files are kept unless `--force`; a method change
  bumps `CLIM_VERSION`.

**Clim/anom layers** (`moda/add_anomalies.py`) added to each daily file:
`<b>_clim` (from the 8-day climatology bin of the date), `<b>_anom` =
`<b>` − `<b>_clim`, and `chlor_a_anom_log` = log10(chlor_a / chlor_a_clim).
- The daily file is rewritten whole (.part → read-back → rename); all
  original variables and attributes are copied unchanged.
- Global attributes `anomaly_climatology`, `anomaly_climatology_created`,
  `anomaly_base_period`, `anomaly_method`, … record which climatology was
  used; a file already carrying the same climatology is skipped.
- Anomalies are given for all cells with data, including straylight cells:
  screen with `STRAYLIGHT_MASK` as for the product bands.
- Shares `make_daily_l3.py`'s lock, so the two never run at once.

```bash
/usr/bin/python3 moda/make_climatology.py --workers 8                  # all 58 files
/usr/bin/python3 moda/add_anomalies.py --start 2002-07-04 --end 2026-12-12 --workers 12
```

## 6d. Still to build

1. Download stage (bounding-box CMR search, final lookback ~9 months, NRT
   tail). The shared archive has finals only to 2026-05-31 and NRT to
   2026-11-16; later days currently come from the subscription folder.
2. 8-day and monthly composites (each with clim/anom layers from the
   matching climatology), time series.
   Check before trusting recent nflh/ABI anomalies: deep-Gulf nflh is
   ~25–40% above the 2015–2020 range from late 2023 on (no step at the
   2021 reprocessing boundary; possibly Aqua orbit drift).
   `pilot/continuity_2021.py`.
3. Nightly driver + status email; cron activation after observed runs.
4. bay4 backup mirror.

---

## 6e. ERDDAP (seashell)

New datasets go to the ERDDAP server `seashell.marine.usf.edu` (the
legacy crontab rsyncs to `/mnt/sd?/<sensor>_<product>_<period>_<region>`).
`erddap/` holds one XML snippet per dataset (pasted into seashell's
`datasets.xml`) and `erddap/push_seashell.sh`, which rsyncs from the local
master on bay4 (`-u -d`, no delete).

| datasetID | source | seashell dir | XML |
|---|---|---|---|
| `moda_sst4_1d_gom` | `/mnt/bay4/gom/L3_1D_moda_v2/SST4/` | `/mnt/sdb/moda_sst4_1d_gom/` | `erddap/moda_sst4_1d_gom.xml` |

The daily files have no time dimension: ERDDAP builds the time axis from the
date in the file name (`***fileName,timeFormat=yyyyMMdd,...`). sst4 is
packed (short, scale 0.005); ERDDAP serves it unpacked as degree_C.

## 7. Monitoring: daily status email

A daily status email is required and stays. Today it comes from the old
`scripts/check_pipeline.py` (cron 08:30, `--email`), which keeps running until
the new version replaces it. The new version will read a small status record
written by each stage (what ran, what was rebuilt, what failed, data
freshness); subject line OK / WARN / FAIL.

---

## 8. Server restart checklist

After any reboot of manglillo:
```bash
df -h /srv/pgs /srv/yin
```
`/srv/pgs` must show `//dtn.forest.usf.edu/tylarmurray` (~111T). It is a CIFS
mount with `nofail`: if it fails, the server boots anyway and `/srv/pgs` is
an empty directory on the root disk, and cron jobs would fill root. Have the
admin remount it before the 08:00 MATLAB cron jobs.

Known nuisance: `~/.bashrc` line 15 points at `/opt/ocssw/--git-base`
(does not exist); should be `export OCSSWROOT=/opt/ocssw`.

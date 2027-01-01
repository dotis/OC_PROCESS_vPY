# DB_vpy — IMaRS Multisensor Ocean Color pipeline

Python + OCSSW replacement for the IMaRS dashboard ocean color and SST processing.
Scope: MODIS-Aqua ocean color (the reference design), MODIS-Aqua night SST4
and VIIRS-SNPP ocean color dailies; PACE OCI dailies (florida); OLCI next.
Region: Gulf of Mexico (GOM) first; further regions are added once the GOM
products are done.

Status (2026-12-18):
- MODIS-Aqua OC daily L3 (`moda/make_daily_l3.py`): full record 2002-07-04
  onward (35 days have no data), R2022.0 L2, updated nightly. Climatology
  (base 2003-2022, 58 files) and clim/anom layers on every day. Live on
  ERDDAP as `moda_oc_1d_gom` since 2026-12-16 (section 6e).
- MODIS-Aqua night SST4 daily (`moda/make_daily_sst4.py`, section 3.6): full
  record 2002-07-04 onward (8,903 days), updated nightly. Climatology (base
  2003-2022) and `sst4_clim`/`sst4_anom` on every day (2026-12-17). Live on
  ERDDAP (`moda_sst4_1d_gom`). 7 days with degenerate 1-line .x granules
  (l2bin segfault) fixed by skipping those granules.
- VIIRS-SNPP OC daily (`make_daily_l3.py --sensor vsnpp`, section 3.6b):
  2012-01-02 to 2026-11-02 (5,354 days; NASA has no VIIRS-SNPP data after
  2026-11-02, record closed). Climatology base 2013-2025 (user: full years),
  bands chlor_a, Kd_490, Rrs_671, par; clim/anom on every day (2026-12-17).
  Live on ERDDAP as `vsnpp_oc_1d_gom` (sdc) since 2026-12-17.
- VIIRS-SNPP night SST daily (`make_daily_sst4.py --sensor vsnpp_sstn`,
  section 3.6c): 2012-01-02 to 2026-11-02 (5,337 days), climatology base
  2013-2025 and `sst_clim`/`sst_anom` on every day (2026-12-17). Live on
  ERDDAP (`vsnpp_sstn_1d_gom`). 2026-12-18: 420 night granules of Dec
  2023-2024 added (NASA's catalog flags them "Day", section 6b), 95 days
  more in 2024; climatology, anomalies and composites rebuilt.
- PAR is all-sky (2026-12-18, user: for NPP): its own l2bin pass without
  the cloud mask, as NASA's L3 PAR (section 3.5). Both OC sensors updated,
  climatologies (`clim_v2`) and anomalies rebuilt; 8-day means now within
  0.6% of NASA (were 8-34% high, clear-sky only).
- 8-day and monthly composites (`moda/make_composite.py`, section 6f) for
  all four products, full records; MODIS ones updated nightly. ERDDAP
  datasets written, waiting for the seashell folders (section 6e).
- Built newest-first: 2025-2026 SST4 and VIIRS are needed by another
  project.
- Nightly CMR fetch + update (`moda/nightly.py`) in cron since 2026-12-16
  (06:00 UTC; MODIS OC + SST4 dailies, anomalies, composites). Not yet
  written: time series. The operational
  system is still the MATLAB flow in `~/DB_files/DB_v24` (see "Ground rules").
- ERDDAP: new datasets are pushed only once finished (section 6e).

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
- **nflh/ABI screening (user 2026-12-19):** the "flh" pass uses NASA's L3
  FLH mask (`config.FLH_FLAGUSE`: ATMFAIL, LAND, HILT, HISATZEN, STRAYLIGHT,
  CLDICE, COCCOLITH, LOWLW, CHLWARN, CHLFAIL, NAVWARN, MAXAERITER, ATMWARN,
  HISOLZEN, NAVFAIL, FILTER, HIGLINT, PRODWARN, MODGLINT); the other bands
  keep LAND,CLDICE,HIGLINT. Test (`pilot/nflh_flag_test.py`, 8-day windows
  Aug 2010, Jan 2018, Jun 2024, vs NASA 8D L3m):

  | flags | nflh vs NASA | r |
  |---|---|---|
  | LAND,CLDICE,HIGLINT | +11 to +26% | 0.73–0.80 |
  | same, straylight level 2 cells removed | +1.5 to +6% | 0.82–0.84 |
  | NASA FLH mask | +0.2 to +1.6% | 0.96–0.97 |

  Cost: fewer nflh/ABI cells (8-day: 10–25% fewer; single days 40–70% of
  the old count). chlor_a/Kd/Rrs agree with NASA within ~1% with the short
  mask, so they keep it. ABI is computed from that pass's nflh and Rrs_547,
  so it needs no separate screen.
- **Negative nflh is not valid** (user 2027-01-01; replaces "negative nflh
  is valid data", 2026-12-19). NASA's current processing (MODIS R2022.0.3
  for 2022+, PACE, and our OLCI l2gen) clamps negative nflh to 0 at L2 and
  flags PRODWARN, which the FLH mask excludes. The older MODIS L2 (R2022.0,
  2002-2021) still carries negative nflh: 2-7% of daily L3 cells per year
  (to -0.5; 0% from 2022), which also lowered the base-period climatology
  and may explain part of the "late-2023 nflh rise". Fix: l2bin's range
  syntax drops L2 pixels with nflh < 0 before binning in every pass that
  bins nflh (`config.L2BIN_RANGE`, l3bprod `nflh=0:100`); test 2018-08-15:
  30,969 negative cells -> 0, every cell >= 0 kept, bins that mixed
  positive and negative pixels keep the positive ones (median 0.038 ->
  0.042). nflh valid_min back to OCSSW's -26470 (+0.00005). Climatology
  clim_v4. Rebuild script: `work/nflh_neg_rebuild_20270102.sh` (MODIS flh
  pass for the whole record, clim, anomalies, composites, push; PACE nflh
  attributes only, its data have no negatives).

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
  level 2 excluded from the climatology, except for par.
- **par is all-sky daily PAR** (user, 2026-12-17, for NPP calculations):
  binned in its own l2bin pass with NASA's L3 PAR mask
  `LAND,NAVFAIL,FILTER,HIGLINT` (no CLDICE; PAR is valid under cloud),
  `area_weighting=2` (same values as 3 for PAR, ~30× faster). The main pass
  still bins par too, so the other bands keep the exact pixel set they had
  (checked identical). par is not straylight-screened in clims/composites
  (`config.STRAY_EXEMPT_BANDS`: straylight affects water-leaving radiance,
  not PAR, and NASA does not screen it). 8-day test vs NASA: clear-sky par
  was +8–34% with coverage ~0.8; all-sky −0.6–+0.2%, r 0.92–0.99, coverage
  0.97–0.98. Existing MODIS dailies were updated with
  `make_daily_l3.py --par-only` (par replaced, everything else copied as
  stored); VIIRS dailies were rebuilt.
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
- Spot test 2026-12-15 (`pilot/compare_legacy_sst4.py`, 30 random dates
  2025–2026; output `/mnt/bay3/gom/PILOT_moda_v2/legacy_compare_sst4/
  spot_sst4_20261215/`): new − legacy median −0.005 °C, RMSD 0.14 °C,
  r 0.99, 98% of cells within 0.5 °C; new vs NASA L3m 4-km median 0.000 °C.
  Coverage +31% vs legacy (the legacy nearest-neighbour mosaic leaves holes
  at swath and cloud edges).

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
- 2025-01-01 to 2026-11-01 built 2026-12-15 (657 days). **NASA has no
  VIIRS-SNPP L2 OC after 2026-11-02** (final and NRT collections, checked
  2026-12-15), so there are no dailies after that. 13 earlier days have no
  Gulf granules at NASA either (e.g. 2026-04-28/29, 2026-07-10 to 07-16).
- Spot test 2026-12-15 (`pilot/compare_legacy.py --sensor vsnpp`, 30 random
  dates 2025-01 to 2026-08; output `/mnt/bay3/gom/PILOT_moda_v2/
  legacy_compare_vsnpp/spot_vsnpp_20261215/`), clean pixels: chlor_a median
  log ratio 0.000, 95% within 10%, r(log) 0.999; Kd_490 0.000, 93%, 0.996;
  Rrs_671 −3.0% (r 0.993). The Rrs_671 offset is NRT vs final: legacy used
  NRT on most of these dates, the new files use NASA finals. With the same
  granule versions on both sides the Rrs_671 difference is −0.2 to −3%
  (median ≈ −0.9%); every larger offset (−4 to −13%) is on an NRT-vs-final
  date. Coverage: +27% (all pixels), +1% (clean). Straylight: new 0 = legacy
  0 for 99.9%, new 2 = legacy 1 for 99.3%, new 1 splits 45/55.

### 3.6c VIIRS-SNPP night SST (SSTN) — decided 2026-12-16
User: set up like MODIS SST4, night only, no nflh/ABI.
- Input: NASA L2 SST (11 um; `VIIRSN_L2_SST`, C1658475743-OB_DAAC; NRT
  C1658475742-OB_DAAC; processing version 2016.2), the same product the
  legacy SSTN files used (SNAP mosaic, `qual_sst < 2`). Sensor key
  `vsnpp_sstn` in `config.SENSORS`; profile in `config.SST_DAILY`.
- Same method as SST4 (`make_daily_sst4.py --sensor vsnpp_sstn`): l2bin
  night=1, `qual_prod=qual_sst`, qual_max=1, flaguse=LAND, area_weighting=2;
  l3mapgen interp=area; same 1-km grid. ~35 s per day.
- Output `V<yyyymmdd>_GOM_SSTN_1D.nc`, variable `sst` (NASA name; legacy
  called it `sstn`). Day = UTC date of the night granules (~06-10 UTC).
- L2: on pgs (`L2_VSNPP_r2022/SSTN`, `L2_VSNPP_sub/SSTN`); the bay4 local
  copy was deleted 2026-12-19 (record closed, all files verified on pgs).
- NASA VIIRS-SNPP SST also ends 2026-11-02 (as OC).
- Spot test 2026-12-16 (`pilot/compare_legacy_sst4.py --sensor vsnpp_sstn`,
  30 random dates 2025-2026; output `/mnt/bay3/gom/PILOT_moda_v2/
  legacy_compare_vsnpp_sstn/spot_vsnpp_sstn_20261216/`): vs legacy median
  diff 0.000 C (range −0.025 to +0.020), RMSD 0.145, r 0.996, 99.1% within
  0.5 C, coverage +36%; vs NASA L3m NSST 4 km median −0.005 C. Legacy uses
  0 as no-data (excluded).
- On 2026-06-10, VIIRS SST was +0.3 C vs MODIS SST4 for the same night
  (not investigated).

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
| `/mnt/bay4/pgs_backup/gom/` | backup of the products on `/srv/pgs/rois2/gom` (legacy L3/MEAN products, csv/time series, parfiles; ~1.1 TiB). Not copied: `L1_*`/`L2_*` (pgs is the L2 store, user 2026-12-19: bay4 holds output products, not L2) and the `*_v2` outputs (master in `/mnt/bay4/gom`). `scripts/backup_pgs.sh`, weekly cron Sun 12:00 UTC; no deletes, previous versions of changed files in `pgs_backup/changed/<date>/`; `LAST_OK` read by the status email (warning after 8 days) | new |
| `/srv/pgs/rois2/gom/L2_MODA_r2022/OC/` | L2 inputs (shared, read-only for new code) | shared |
| `/srv/pgs/rois2/gom/L3_1D_moda_v2/OC/` | published copy of the new daily L3 (`moda/publish_pgs.py` catches up after outages; old-py files of the same name are overwritten as days are rebuilt) | new |
| `/mnt/bay3/gom/L2_moda_sst4_local/{r2022_SST4,sub}` | local mirror of the MODIS-Aqua SST4 L2 (only `*.L2.SST4*`; on bay3 since 2026-12-19, all files also on pgs) | new |
| `/mnt/bay4/gom/L3_1D_moda_v2/SST4/`, `/mnt/bay3/gom/L3_1D_moda_v2/SST4/` | night SST4 dailies `A<yyyymmdd>_GOM_SST4_1D.nc` (master, SSD copy); state in `/mnt/bay3/gom/state_moda_v2/daily_sst4/` | new |
| `/srv/pgs/rois2/gom/L3_1D_moda_v2/SST4/` | published copy of the SST4 dailies | new |
| `seashell:/mnt/sdb/moda_sst4_1d_gom/` | ERDDAP copy of the SST4 dailies (section 6e) | new |
| `seashell:/mnt/sdb/moda_oc_1d_gom/` | ERDDAP copy of the MODIS OC dailies (section 6e) | new |
| `/mnt/bay4/gom/L2_vsnpp_local/` | VIIRS-SNPP L2 OC local copy: **deleted 2026-12-19** (record closed; every file verified on pgs `L2_VSNPP_r2022/OC`, `L2_VSNPP_sub`). For a rebuild: `moda/sync_l2_local.py --sensor vsnpp` | removed |
| `/mnt/bay4/gom/L3_1D_snpp_v2/OC/`, `/mnt/bay3/gom/L3_1D_snpp_v2/OC/`, `/srv/pgs/rois2/gom/L3_1D_snpp_v2/OC/` | VIIRS-SNPP dailies (master, SSD copy, published); state in `/mnt/bay3/gom/state_snpp_v2/daily/` | new |
| `/mnt/bay4/gom/L2_vsnpp_sstn_local/` | VIIRS-SNPP L2 SST local copy: **deleted 2026-12-19** (every file verified on pgs `L2_VSNPP_r2022/SSTN`, `L2_VSNPP_sub/SSTN`). For a rebuild: `moda/sync_l2_local.py --sensor vsnpp_sstn` | removed |
| `/mnt/bay4/gom/L3_1D_snpp_v2/SSTN/`, `/mnt/bay3/gom/L3_1D_snpp_v2/SSTN/`, `/srv/pgs/rois2/gom/L3_1D_snpp_v2/SSTN/` | VIIRS-SNPP night SST dailies; state in `/mnt/bay3/gom/state_snpp_v2/daily_sstn/` | new |
| `/mnt/bay4/gom/L2_superseded/`, `L2_superseded_vsnpp/` | old L2 versions replaced by `update_l2_reprocessed.py` (backup) | new |
| `/mnt/bay4/gom/L3_CLIM_moda_v2/OC/` | **local master** of the climatologies (58 files, section 6c) | new |
| `/mnt/bay3/gom/L3_CLIM_moda_v2/OC/` | SSD working copy of the climatologies (read by `add_anomalies.py`) | new |
| `/srv/pgs/rois2/gom/L3_CLIM_moda_v2/OC/` | published copy of the climatologies | new |
| `/mnt/bay4/gom/L3_{8D,MO}_{moda,snpp}_v2/{OC,SST4,SSTN}/` | **local master** of the 8-day and monthly composites (section 6f); SSD copies under `/mnt/bay3/gom/`, published copies under `/srv/pgs/rois2/gom/` | new |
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
- **Day/night comes from the granule time, not from CMR** (2026-12-18):
  NASA's catalog `DayNightFlag` is wrong for many SST granules from Dec
  2023 through 2024 (MODIS SST4 ~640, VIIRS SST ~1,000 night passes
  labelled "Day"; OC collections are fine). The night-only SST gap fill had
  skipped 420 VIIRS night granules (95 days of 2024). `config.gom_day_night`
  now classifies by start time over the GOM (night ~05–10 UTC, day ~17–21
  UTC); the daily builders still check the file's own `day_night_flag`,
  which is correct.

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

**Per sensor** (`--sensor` on both scripts; settings in `config.CLIM_SENSORS`,
user 2026-12-16):

| sensor | base | bands | files |
|---|---|---|---|
| `moda` | 2003-2022 | chlor_a, Kd_490, Rrs_667, nflh, par, ABI | `GOM_MODA_OC_CLIM_*` |
| `vsnpp` | 2013-2025 (full years only) | chlor_a, Kd_490, Rrs_671, par | `GOM_VSNPP_OC_CLIM_*` |
| `moda_sst4` | 2003-2022 | sst4 | `GOM_MODA_SST4_CLIM_*` |
| `vsnpp_sstn` | 2013-2025 | sst | `GOM_VSNPP_SSTN_CLIM_*` |

SST: no straylight mask, arithmetic means, layers stored to 4 significant
digits (OC 3). The nightly adds SST4 layers once its 46 8-day files exist.
Adding layers changes the files' variables: push to ERDDAP only after every
file of a dataset has them, together with the updated dataset XML.

## 6d. Still to build

1. Download stage (bounding-box CMR search, final lookback ~9 months, NRT
   tail). The shared archive has finals only to 2026-05-31 and NRT to
   2026-11-16; later days currently come from the subscription folder.
2. DONE 2026-12-18: 8-day and monthly composites (section 6f). Still to
   build: time series.
   Check before trusting recent nflh/ABI anomalies: deep-Gulf nflh is
   ~25–40% above the 2015–2020 range from late 2023 on (no step at the
   2021 reprocessing boundary; possibly Aqua orbit drift).
   Update 2026-12-19: R2022.0.3 (the processing of the recent years)
   clamps nflh at ~0 while earlier processing kept negatives, which can
   raise recent means; recheck after the nflh rebuild (NASA FLH mask,
   negatives kept).
   `pilot/continuity_2021.py`.
3. DONE 2026-12-16: nightly driver `moda/nightly.py` (CMR fetch, no
   subscriptions) in cron at 06:00 UTC; status email 08:30 UTC reads
   `work/status/nightly_last.json` and checks ERDDAP. Original plan:
   Include: `update_l2_reprocessed.py` (finals, then `--nrt` tail) for
   moda and moda_sst4; daily builds; `erddap/push_seashell.sh`. Pin
   `/usr/bin/python3`. No VIIRS-SNPP updates: its record ends 2026-11-02
   (user, 2026-12-16), so vsnpp/vsnpp_sstn are one-time builds.
4. DONE 2026-12-19: storage roles (user): pgs = L2 store (flaky but large), bay4 = output products, seashell = ERDDAP copy of the outputs. New L2 downloads go to pgs nightly (`update_l2_reprocessed.py --pgs`; 13,244 queued granules, 794 GB, copied 2026-12-19). bay4 backup of the pgs products (not L2), `scripts/backup_pgs.sh`, weekly; section 4 table. Separate from root's rclone backup of `/srv/pgs/gom` to Box (running since 2026-12-08, not ours).
5. SST4 2002-2024 and VIIRS 2012-2024 dailies (VIIRS: replace the 2,734
   outdated 2022-2024 granules first); clim/anom for SST4 and VIIRS.
6. DONE: ERDDAP datasets for the VIIRS OC dailies; composite XMLs written
   (live once the seashell folders exist, section 6e).

7. DONE 2026-12-22: PACE and OLCI L2 for the florida box (-89..-79.5W,
   24..31N), `moda/fetch_l2_subset.py` (CMR + `l2extract` cut, stored on
   pgs), in the nightly run. PACE V3.2 AOP/BGC/IOP in
   `florida/L2_pace_v2/`; OLCI S3A/S3B EFR L2 OC filled into the existing
   `florida/L2_OLCIS3{A,B}_R2022_0/OC`.
   DONE 2026-12-27: PACE daily L3 (`moda/make_daily_pace.py`), florida,
   2024-03-05 on: same 1/96 grid as MODIS (florida box = MODIS rows 0-671,
   cols 864-1775) and same masking scheme (user 2026-12-25). AOP: Rrs, all
   172 bands, (wavelength, lat, lon); avw; nflh; ABI. BGC: chlor_a,
   carbon_phyto (poc and pic dropped 2026-12-29, user: removed from the
   code and stripped from the existing files). IOP: aph_442, adg_442, bbp_442, bbp_s. One l2bin
   pass per product. 966 days (AOP 49 GB, BGC 1.9 GB, IOP 1.4 GB) on bay4
   (`/mnt/bay4/florida/L3_1D_pace_v2`), copy on pgs (replaced the earlier
   Python files). In the nightly run, with NOAA-20/21 VIIRS L2 OC
   (`gom/L2_VJ1_r2022`, `gom/L2_VJ2_r2025`, GoM-box cuts on pgs).
   NASA spot-check 2026-12-28 (`pilot/compare_pace_nasa.py`, 8 days
   2024-06..2026-09, ours averaged to NASA's 4 km L3m DAY, aligned 4x4):
   every band (chlor_a, carbon_phyto, poc, pic [since dropped], aph/adg/bbp_442, bbp_s,
   avw, nflh, Rrs 413-678) median ratio 0.999-1.002; on clean cells
   (STRAYLIGHT_MASK 0) r 0.96-1.00. Coverage ours/NASA ~1.6x (NASA's L3
   uses 16 flags; ours the MODIS scheme); nflh ~0.9x (same FLH mask).
   One outlier: nflh 2025-04-20 ours +24% (r 0.995): NASA's L3m (made
   2026-05-16) predates the current L2 granules (re-made 2026-05-29, still
   V3.2), so NASA's file is the stale one.
   DONE 2026-12-28/29: PACE dailies on ERDDAP (section 6e), next to the
   legacy PACE datasets (kept for now, user). Four datasets, because ERDDAP
   needs every variable of a dataset on the same axes: `pace_rrs_1d_fl`
   (Rrs with a wavelength axis, 346-719 nm, 172 values; one variable, the
   user chose this over legacy-style Rrs_<nm> variables 2026-12-28),
   `pace_aop_1d_fl` (avw, nflh, ABI), `pace_bgc_1d_fl`, `pace_iop_1d_fl`.
   `pace_rrs_1d_fl` opens Make A Graph / Data Access on a full spectrum at
   one pixel (defaultGraphQuery/defaultDataQuery: 2026-12-10, 26.0N 83.0W,
   a clear day; the latest day is often cloudy at any one pixel). Users
   pick a pixel by typing lat/lon (single value, or Start = Stop in the
   Data Access form); ERDDAP snaps to the nearest cell. Example:
   `.../griddap/pace_rrs_1d_fl.csv?Rrs[(2026-12-10)][][(26.0)][(-83.0)]`.
   PACE climatology (user 2026-12-29), needed BEFORE the 8-day/monthly
   composites: base 2024-2026, built in January 2027 once 2026 is final;
   a bin needs >= 2 years (Jan-Feb have only 2025-2026); rebuilt each
   January as years are added (base years in the file names). Rrs (all
   172 bands) is in the climatology, and the dailies get clim/anom layers
   too (as MODIS). Code to write then: `make_climatology_pace.py`,
   `add_anomalies_pace.py` (3-D Rrs layers; the MODIS code is 2-D only).
   `moda/make_composite_pace.py` (committed DRAFT, not in nightly): 8-day
   and monthly composites, MODIS method (NASA 8-day periods, geometric
   mean for chlor_a, straylight level 2 dropped, mean of daily ABI),
   packed like the dailies, `<b>_ndays` (Rrs_ndays 2-D: all bands valid
   in the same cells). Tested on October 2025: AOP 8-day 48 s and month
   140 s, 4.7 GB RAM per worker, ~92 MB per file; BGC/IOP seconds, 3-4 MB.
   Anomaly layers to be added once the climatology exists.
   Next: OLCI daily L3 (south_fl, 300 m; user 2026-12-29): chlor_a,
   Kd_490, visible Rrs 400-681 (10 bands, no 709), MODIS masking scheme,
   S3A and S3B separate. The legacy leftovers in the OLCI L2 folders (11
   misnamed NRT files) were deleted 2026-12-29 (user OK).

   **OLCI FLH pilot (2026-12-30, `work/olci_flh_pilot.py`, results in
   `/mnt/bay2/scratch_moda_v2/olci_flh_pilot/`: report.txt, report2.txt,
   scatter.png, maps_bloom.png).** NASA's OLCI L2 has no nflh. Pilot FLH
   = nLw681 - linear baseline 665/709 (nLw = Rrs x F0), binned with
   NASA's FLH mask on the MODIS grid, 32 days (2024-03 to 2026-02, the 2
   clearest per month + 10 highest-nflh days), 42 OLCI scenes, compared
   pixel by pixel with our MODIS and PACE nflh dailies.
   - Against PACE: r 0.86-0.88, slope ~1.1, median bias +0.04 W m-2 um-1
     sr-1. Against MODIS: slope ~2.1, but PACE against MODIS is 1.9 too
     (MODIS nflh compresses the range in these coastal waters), so PACE
     is the better reference.
   - The offset is not one constant: -0.11 to +0.15 per scene; S3B ~0.05
     lower than S3A on the same days; a step at an OLCI camera boundary
     (~81.8W) in some S3A scenes. One global correction barely helps.
   - Cause: the scene bias follows the clear-water FLH (r = 0.94) and the
     clear-water nLw709 (r = -0.82; Rrs709 is negative in clear water,
     an atmospheric-correction residual that lowers the baseline), not
     aot_865 (r ~ 0).
   - Round 2, per-scene correction: FLH - median(FLH where OLCI chlor_a
     < 0.2, >= 300 px) + 0.0455 (PACE clear-water nflh, training days
     only). Held-out scenes vs PACE: spread of scene biases 0.066 ->
     0.027, pooled bias +0.046 -> -0.006 (vs MODIS 0.054 -> 0.021). Pixel
     scatter within scenes (~0.04) and the camera step are not changed;
     3 of 39 scenes have too little clear water.

   **OLCI from L1 with our own l2gen (user 2026-12-30: keep the NASA
   atmospheric correction, same way for all dates; not ESA L2/SNAP).**
   - NASA's OLCI EFR L2 (R2022) ends 2026-04-14 (final and NRT); NASA's
     L1 EFR (OB_DAAC, `OLCIS3[AB]_L1_EFR`, ~835 MB zip per granule) runs
     to the present. L1 archive gaps: S3A 2018-19 ~176 granules/yr over
     south_fl vs ~243 L2/yr; NR and NT versions of the same granule.
   - Test granule 2024-12-02 S3A: our l2gen (OCSSW 8.2.3, NASA defaults,
     getanc MERRA2/CMC) reproduces NASA's R2022 L2 exactly (Rrs all
     bands, chlor_a, aot_865: r = 1.0000, median difference 0; 98% of
     flags identical). l2gen makes nflh for OLCI on request (l2prod +=
     nflh; NASA leaves it out of the OLCI suite), with the same 681 vs
     665/709 definition as the pilot. ~7 min per granule cropped to
     south_fl. Needed `update_luts common` (leap-second tables into
     `ocssw_pace/var`); environment OCSSWROOT, OCDATAROOT, LIB3_BIN=
     $OCSSWROOT/opt/bin, OCVARROOT=$OCSSWROOT/var.
   - l2gen CLAMPS negative nflh to 0 at L2 (valid_min = 0) AND sets
     PRODWARN on exactly those pixels (2026-01-08 S3A: 150,718 of 151,176
     PRODWARN pixels sit at the floor). PRODWARN is in NASA's FLH mask,
     so negative-FLH pixels drop out of L3 nflh altogether. This is why
     NASA's (and our) MODIS and PACE nflh never reach 0; our nflh comment
     "negatives kept" is misleading - to be reworded. Adding nflh to the
     OLCI l2prod therefore raises PRODWARN (12% vs NASA's 0.1% on that
     granule); the other flag differences vs NASA's R2022 L2 (COASTZ,
     OPSHAL, LAND 0.7%) come from OCSSW 8.2.3's newer land/bathymetry
     files. Rrs r = 1.0000 on 8 granules Jan 2026 (same MERRA2/CMC
     ancillary as NASA).
   - Grid test: l2bin Q + l3mapgen qkm give 864 x 1344 cells nested
     exactly 4x4 in the MODIS cells. l2bin area_weighting=3 (MODIS) takes
     330 s per pass per granule at 250 m; area_weighting=1 takes 12 s and
     gives the same chlor_a (median 0.0000, 90% within +-0.25%, 0.2% of
     cells > 5%): OLCI uses 1 (config.OLCI_AREA_WEIGHTING), rowgroup=900.
   - DRAFT code 2026-12-31: `moda/process_olci_l2.py` (CMR OB_DAAC L1 EFR,
     NT over NR, getanc, l2gen cropped to the box + 0.05 deg, read check,
     store on pgs `south_fl/L2_OLCIS3<A|B>_l2gen/S3A_OLCI_EFR.<start>.
     L2.OC.nc`, L1 deleted; state work/olci_l2/<sensor>.csv) and
     `moda/make_daily_olci.py` (passes main chlor_a, kd Kd_490, rrs 10
     bands, flh nflh, flhraw Rrs 665/681/709 + chlor_a with the FLH mask
     minus PRODWARN -> nflh_adj, stray; output bay4 `south_fl/
     L3_1D_olci_v2/<S3A|S3B>/<S3A|S3B><ymd>_SOUTHFL_OC_1D.nc`, copy on
     pgs; ~12 MB/day, 2-3 min/day). l3mapgen names Kd_490 "Kd490" for
     OLCI (share/olci/product_alias.json); written as Kd_490. Settings in
     config.py (OLCI_*). Test day S3B 2026-01-21 vs PACE (1/96): nflh
     r 0.955 bias +0.085; nflh_adj bias -0.030.
   - 2026 TEST YEAR DONE 2026-12-31: L2 241 S3A + 255 S3B granules, all
     stored, 0 failed (2 x 10 workers, downloads ~40 MB/s total, ~1 h 55
     min); dailies S3A 131 ok / 110 empty (cloud), S3B 123 / 132, 0
     failed, 9-13 good days per month per sensor all year, including
     after NASA's EFR L2 ended (2.7 GB for the year). Evaluation
     (`work/olci_2026_eval.py` -> `/mnt/bay2/scratch_moda_v2/
     olci_flh_pilot/eval2026.txt`; OLCI averaged 4x4 to 1/96, vs PACE):
     - chlor_a: median log10 ratio -0.001 (S3A) / +0.006 (S3B), r 0.98.
     - nflh (l2gen): median scene bias +0.029 (S3A) / +0.047 (S3B), sd
       ~0.06, larger in winter (+0.06..+0.09 Jan-Feb).
     - nflh_adj: with one target (0.0455) the bias was -0.02..-0.05 in
       Jun-Dec: PACE's clear-water nflh has a seasonal cycle (0.034 Apr
       to 0.082 Sep). Target now monthly (config.OLCI_FLH_TARGET, PACE
       2024-03..2026-12): median scene bias -0.004 (S3A) / -0.003 (S3B),
       sd 0.037 / 0.035, monthly means within +-0.015 except Dec -0.027.
       Caveat: the monthly targets come from PACE data that include 2026,
       so this check is not fully independent.
     - S3A and S3B never shared a day with enough overlap in 2026 (they
       see south_fl on alternate days), so no same-day S3A/S3B check.
   - ABI added (user 2027-01-01): Hu and Feng (2016) from the flh pass
     (nflh + Rrs_560). OLCI has no 547 nm band, so Rrs_547 = 0.985 *
     Rrs_560 + 0.00042 (config.OLCI_ABI_547_FROM_560; fit to PACE OCI
     Rrs_547.4 vs Rrs_560.1, south_fl 2024-2026, 2.0 M pixels). With PACE
     nflh this gives ABI -0.3% median (p5/p95 -2.5%/+3.2%) vs the true
     547 band; Rrs_560 unchanged would give +2.6%. ABI inherits l2gen
     nflh's positive bias (test S3B 2026-01-21 vs PACE ABI: r 0.88,
     median +0.069). The 2026 dailies need rebuilding (--force) to get ABI.
   - User 2027-01-01: full record approved for after the power shutdown;
     OLCI goes on ERDDAP once the record is built.
   - Plan: L1 EFR -> l2gen (OC suite + nflh), cropped to south_fl, all
     dates (S3A 2016-, S3B 2018-; ~4,600 granules, ~3.8 TB transient
     download, ~1 day on 24 cores) -> new L2 folders on pgs
     (`/srv/pgs/rois2/south_fl/`); NASA's R2022 L2 stays as it is. Daily
     L3 on the 1/384 degree grid (nested 4x4 in the MODIS grid) with
     `nflh` (l2gen, clamped like MODIS/PACE) and a per-scene corrected
     FLH from the unclamped binned Rrs. Test on 2026 first (covers the
     months after NASA's L2 ended and overlaps it Jan-Apr), full run
     after the 2027-01-06 power shutdown.
8. Grids (user 2026-12-22), after the current sensors are done:
   - VIIRS at its native 750 m: rebuild VIIRS-SNPP OC/SST on a 750 m grid,
     and build NOAA-20 and NOAA-21 (L2 fetch after PACE/OLCI) on 750 m.
   - OLCI at 300 m, on a new `south_fl` region (the whole Gulf at 300 m
     is too big and slow). Extent: keep the current OLCI products' extent
     = the published OLCI daily means (`florida/MEAN_1D_OLCI`, ERDDAP
     `s3a/s3b_olci_1d_florida`): 83.25-79.75W, 24.0-26.25N (user
     2026-12-22). (Was: inside the florida L2 cut box, so no re-fetch
     needed; superseded 2026-12-30 by our own l2gen from L1, above.)
     Not chosen: legacy mosaics (89-79.36W, 24-30.2N), old-python
     `sfl/L3_1D_s3a_v2` (89-78.5W, 24-31N).

## 6f. Composites (`moda/make_composite.py`)

8-day and monthly composites from the daily files (decided 2026-12-17/18).
- **Windows**: 8-day = fixed day-of-year periods 1–8, 9–16, …, 361–366
  (NASA's 8-day periods and our 8-day climatology bins; the last has 5–6
  days); monthly = calendar months. The current window is built from the
  days so far and rebuilt as days arrive.
- **Per pixel**: mean of the window's daily values, each day counted once;
  geometric for chlor_a and Kd_490, arithmetic otherwise.
  `<band>_ndays` = number of daily values used.
- **Straylight**: daily values in STRAYLIGHT_MASK level 2 cells excluded
  (legacy `sl_mask==1`), except par; level 1 kept. No mask for SST.
- **Clim/anom**: matching climatology (8-day bin or month), same layers as
  the dailies (`add_anomalies.add_clim_anom_vars`).
- Files: `<L><start>_<end>_GOM_<TAG>_<8D|MO>.nc`, e.g.
  `A20240601_20240608_GOM_OC_8D.nc`, in `L3_8D_*_v2/` and `L3_MO_*_v2/`
  next to the dailies (bay3 SSD copy, bay4 master, pgs copy). A window is
  rebuilt only when its daily files (list or mtimes) changed.
- Sizes: MODIS OC 8-day ~52 MB/file (58 GB), all composites ~125 GB.
- Empty windows (no data at NASA): MODIS 2022-04-07→14; VIIRS 2022-07-28→
  08-04; VIIRS SST 2012-01-01→16 and 2022-07-28→08-04.
- Nightly (`moda/nightly.py`): MODIS OC and SST4, 8-day and monthly, over
  the finals windows (windows whose dailies are unchanged are skipped in
  ~1 s). VIIRS composites are one-time builds (record closed).

Spot check vs NASA (`pilot/compare_composites.py`, 2026-12-18): the
production composites, 8 windows per sensor and period spread over the
record, our 1-km values averaged to NASA's 4-km cells vs NASA 8D and MO
L3m (medians over windows; output
`/mnt/bay3/gom/PILOT_moda_v2/composite_compare/<sensor>/prod_<8D|MO>/`):

| | chlor_a | Kd_490 | red Rrs | nflh | par (all-sky) | SST (°C) |
|---|---|---|---|---|---|---|
| MODIS 8D | ×0.995, r ≥0.989 | ×1.000 | −0.8% | +4% (to +13%), r 0.78–0.90 | −0.2% | SST4 −0.05, SD 0.09–0.14 |
| MODIS MO | ×0.975, r ≥0.987 | ×0.993 | −1.7% | +16% (to +28%), r 0.83–0.91 | −0.4% | SST4 −0.10, SD 0.07–0.19 |
| VIIRS 8D | ×0.997, r ≥0.987 | ×0.998 | −1.3% | – | 0.0% | −0.03, SD 0.12–0.19 |
| VIIRS MO | ×0.981, r ≥0.989 | ×0.994 | −2.3% | – | +0.2% | −0.07, SD 0.12–0.16 |

Coverage vs NASA 0.97–1.0 (SST 0.93–0.98). NASA has no MODIS L3m for
October 2026 (yet). The monthly chlor_a gap comes from the method: NASA
bins the linear values (arithmetic), we take geometric means (stated in
each variable's `method` attribute; kept by decision 2026-12-18). An
arithmetic mean of our dailies gives ×0.988 (June 2024) and ×1.002
(January 2018) instead of ×0.963 and ×0.986. The gap is larger for months
than for 8 days because a month has more day-to-day variation. The nflh
row is from before 2026-12-19: nflh was high because of the screening and
the dropped negatives (section 3.3); rebuilt with NASA's FLH mask.
After the rebuild (2026-12-20, same windows, production composites):
nflh 8D +0.9% (+0.2 to +1.9%), r 0.96–0.98, coverage 0.91–0.97; MO +2.4%
(+2.0 to +4.5%), r 0.97–0.98, coverage 0.98. chlor_a, Kd_490, Rrs_667 and
par unchanged (`composite_compare/moda/prod_<8D|MO>_flh/`).

Earlier check vs the legacy 7-day files (test builds for the same
Monday–Sunday weeks; legacy = medians): MODIS chlor_a ×1.002, r 0.994;
Kd_490 ×1.000; Rrs_667 −0.8%; ABI +4%. Remaining differences are
scattered along cloud edges and coasts.

```bash
/usr/bin/python3 moda/make_composite.py --sensor moda --period 8D --start 2002-07-04 --workers 16
/usr/bin/python3 moda/make_composite.py --sensor vsnpp_sstn --period MO --start 2012-01-02 --end 2026-11-02 --workers 16
/usr/bin/python3 moda/make_composite.py --sensor moda --window 2024-06-03 2024-06-09 --out DIR   # any window, test
/usr/bin/python3 pilot/compare_composites.py --sensor moda --period MO --nasa 2024-06-10 --name prod_MO
/usr/bin/python3 pilot/compare_composites.py --sensor moda --legacy 2024-06-03
```

---

## 6e. ERDDAP (seashell)

Server: `seashell.marine.usf.edu`, ERDDAP in a docker container
(https://erddap.marine.usf.edu/erddap/). Policy (user, 2026-12-15): a new
dataset is pushed only once it is finished (e.g. MODIS OC dailies after the
rebuild and the clim/anom layers). The legacy gpt/MATLAB datasets stay until
the user removes them.

| datasetID | source (local master) | seashell dir | status |
|---|---|---|---|
| `moda_sst4_1d_gom` | `/mnt/bay4/gom/L3_1D_moda_v2/SST4/` | `/mnt/sdb/moda_sst4_1d_gom/` | live 2026-12-15; full record + clim/anom live 2026-12-17 (values checked vs files) |
| `moda_oc_1d_gom` | `/mnt/bay4/gom/L3_1D_moda_v2/OC/` | `/mnt/sdb/moda_oc_1d_gom/` | live 2026-12-16 (2002-07-04 → 2026-12-10; first load after restart ~7 min) |
| `vsnpp_sstn_1d_gom` | `/mnt/bay4/gom/L3_1D_snpp_v2/SSTN/` | `/mnt/sdc/vsnpp_sstn_1d_gom/` | live 2026-12-16; full record 2012-01-02 → 2026-11-02 + clim/anom live 2026-12-17 (values checked vs files) |
| `vsnpp_oc_1d_gom` | `/mnt/bay4/gom/L3_1D_snpp_v2/OC/` | `/mnt/sdc/vsnpp_oc_1d_gom/` | live 2026-12-17 (2012-01-03 → 2026-11-01, 5,354 files, 119 GB, clim/anom; values checked vs files) |
| `moda_oc_8d_gom` | `/mnt/bay4/gom/L3_8D_moda_v2/OC/` | `/mnt/sdb/moda_oc_8d_gom/` | live 2026-12-18 (values verified); 1,124 files, 58 GB |
| `moda_sst4_8d_gom` | `/mnt/bay4/gom/L3_8D_moda_v2/SST4/` | `/mnt/sdb/moda_sst4_8d_gom/` | live 2026-12-18 (values verified); 1,124 files, 9 GB |
| `moda_oc_mon_gom` | `/mnt/bay4/gom/L3_MO_moda_v2/OC/` | `/mnt/sdd/moda_oc_mon_gom/` | live 2026-12-18 (values verified); 294 files, 17 GB |
| `moda_sst4_mon_gom` | `/mnt/bay4/gom/L3_MO_moda_v2/SST4/` | `/mnt/sdd/moda_sst4_mon_gom/` | live 2026-12-18 (values verified); 294 files, 3 GB |
| `vsnpp_oc_8d_gom` | `/mnt/bay4/gom/L3_8D_snpp_v2/OC/` | `/mnt/sdd/vsnpp_oc_8d_gom/` | live 2026-12-18 (values verified); 682 files, 25 GB |
| `vsnpp_oc_mon_gom` | `/mnt/bay4/gom/L3_MO_snpp_v2/OC/` | `/mnt/sdd/vsnpp_oc_mon_gom/` | live 2026-12-18 (values verified); 179 files, 7 GB |
| `vsnpp_sstn_8d_gom` | `/mnt/bay4/gom/L3_8D_snpp_v2/SSTN/` | `/mnt/sdd/vsnpp_sstn_8d_gom/` | live 2026-12-18 (values verified); 680 files, 6 GB |
| `vsnpp_sstn_mon_gom` | `/mnt/bay4/gom/L3_MO_snpp_v2/SSTN/` | `/mnt/sdd/vsnpp_sstn_mon_gom/` | live 2026-12-18 (values verified); 179 files, 2 GB |
| `pace_rrs_1d_fl` | `/mnt/bay4/florida/L3_1D_pace_v2/OC_AOP/` | `/mnt/sdd/pace_aop_1d_fl/` (shared with aop) | live 2026-12-28 (values verified 3 dates); Rrs (wavelength, lat, lon); default view = full spectrum at one pixel |
| `pace_aop_1d_fl` | `/mnt/bay4/florida/L3_1D_pace_v2/OC_AOP/` | `/mnt/sdd/pace_aop_1d_fl/` | live 2026-12-28 (values verified); avw, nflh, ABI; 969 files, 49 GB |
| `pace_bgc_1d_fl` | `/mnt/bay4/florida/L3_1D_pace_v2/OC_BGC/` | `/mnt/sdd/pace_bgc_1d_fl/` | live 2026-12-28 (values verified); 968 files, 1.9 GB |
| `pace_iop_1d_fl` | `/mnt/bay4/florida/L3_1D_pace_v2/OC_IOP/` | `/mnt/sdd/pace_iop_1d_fl/` | live 2026-12-28 (values verified); 969 files, 1.4 GB |

Composite dates (user 2026-12-29): ERDDAP time = the composite's start
date. The composite XMLs state the rule on the time axis (`comment`) and in
the summary (8-day: time to time + 7 days, the last period of a year ends
31 December; monthly: the calendar month), set `time_coverage_resolution`
(P8D / P1M), and have `accessibleViaFiles` on, so
`/erddap/files/<id>/` lists every file, whose name carries the exact start
and end dates (`A20261227_20261231_GOM_OC_8D.nc`). (ERDDAP griddap cannot
hold a per-time-step start/end variable: every variable must use all
axes.) Do the same for the PACE composites.
Update 2026-12-29 (user): ERDDAP sets time_coverage_start/end itself from the
time axis (whole record on the dataset page; start = end = start date in a
one-composite download), so every composite now also has `composite_start`
and `composite_end` (lat, lon fields of one value, seconds since 1970; e.g.
2026-12-19T00:00:00Z and 2026-12-26T23:59:59Z): requested with the data
they give each composite's exact dates. Added by `make_composite.py`
(`add_period_vars`, also used by `make_composite_pace.py`); existing files
backfilled by `work/add_period_vars_20261229.py` (+43 kB per file).

Composite IDs use `_8d_` / `_mon_` (the legacy sets are `_7d_` / `_mo_`;
`vsnpp_oc_mo_gom` is still a live legacy set). Composite XMLs and READMEs
are generated: `python3 erddap/make_composite_xml.py` (from the daily XMLs;
edit those or the generator). `push_seashell.sh` skips a composite folder
that does not exist on seashell yet.

Disk placement on seashell (user, 2026-12-16; all three 9.1 TB disks had
>= 7 TB free): spread new datasets so no disk takes all the load.
- sdb: `moda_sst4_1d_gom`, `moda_oc_1d_gom`; the new MODIS 8-day sets will
  replace the legacy `moda_oc_7d_*` sets here (~490 GB freed).
- sdc: `vsnpp_sstn_1d_gom`, `vsnpp_oc_1d_gom`.
- sdb also: `moda_oc_8d_gom`, `moda_sst4_8d_gom` (to replace the legacy
  MODIS 7-day sets).
- sdd: the other composites (monthly, VIIRS); keep room for PACE AOP growth
  (~1 GB/file).

Adding a dataset:
1. Remote folder (on seashell; the disk roots `/mnt/sd[bcd]` are root-owned):
   ```
   sudo mkdir /mnt/sdX/<datasetID>
   sudo chown dotis:imars-common /mnt/sdX/<datasetID>
   ```
2. Files: add a `push <local> <remote>` line to `erddap/push_seashell.sh`
   (rsync from the bay4 master, `-u -d`, no delete; run nightly by
   `moda/nightly.py`). Push the full set once by hand before step 3.
3. XML: write `erddap/<datasetID>.xml` here (copy of record) and add it to
   https://github.com/USF-IMARS/erddap-config as
   `datasets/<datasetID>/dataset.xml` (+ `README.md`). The user commits there:
   this machine's GitHub key is a deploy key for this repo only. A GitHub
   Action rebuilds `datasets.xml` on every push to main.
   (2026-12-17: GitHub refused one edit/upload of `vsnpp_sstn_1d_gom` until a
   comment line was removed; if that happens, check the file itself.)
4. Pull on seashell (root's cron also pulls main every 30 min):
   ```
   sudo git -C /root/docker_volumes/erddap-config pull
   ```
   No restart needed: the container mounts the config folder (fixed
   2026-12-16, `erddap/ERDDAP_restart_fix.md`). ERDDAP finds a new dataset
   at its next major LoadDatasets (about every 15 min). The first load of a
   big dataset takes several minutes (5,400 files: ~4 min).
5. Check https://erddap.marine.usf.edu/erddap/status.html, compare a
   subset with the local files, and add the datasetID to `ERDDAP_DATASETS`
   in `scripts/check_pipeline.py` (status email).

Changing a dataset (edited `dataset.xml`: new variables, attributes,
palettes): steps 3-4, then flag it, because ERDDAP reloads an already
loaded dataset only every `reloadEveryNMinutes` (1440 = daily) or on a
restart:
```
sudo docker exec erddap touch /erddapData/flag/<datasetID>
```
ERDDAP polls the flag folder, reloads that dataset within seconds (re-reads
its definition and re-scans its files), and deletes the flag. Several IDs
can go in one `touch`. If ERDDAP seems stuck on an old file list, the hard
flag also discards its cached file table:
```
sudo docker exec erddap touch /erddapData/hardFlag/<datasetID>
```
Not needed for new daily files: the nightly push is picked up on the next
request (`updateEveryNMillis` 10000).

If files change layout (e.g. clim/anom variables added): push all files
first (the old XML keeps working with the extra variables), then change the
XML and flag, so the dataset never mixes layouts.

Notes:
- The daily files have no time dimension: ERDDAP builds the time axis from
  the date in the file name (`***fileName,timeFormat=yyyyMMdd,...`). sst4 is
  packed (short, scale 0.005); ERDDAP serves it unpacked as degree_C
  (missing = NaN). Checked: ERDDAP value = file value.
- ssh from manglillo: seashell's account home is `/srv/yin/dotis`, but
  `/srv/yin` is not mounted there (not in its fstab; yinmaster is on a private
  network). Fixed 2026-12-15 by creating `/srv/yin/dotis/.ssh` locally on
  seashell with the `id_rsa` key. Key ssh had been failing since ~2026-08
  (seashell disks remounted 2026-08-14), so the legacy crontab pushes
  stopped then; they resume on their next runs.
- Legacy crontab fixed 2026-12-15: `/mnt/sda` no longer exists on seashell;
  the `s3a_olci_1d_florida` and `IMERG_monthly_global_precip` lines now target
  `/mnt/sdd` (backup of the old crontab: `work/crontab_backup/`, not in git).
- Removed 2026-12-15 (user): six short-window legacy 7-day files
  (`*_20260601_20260603_*`, `*_20260602_20260603_*`, `*_20260603_20260603_*`,
  `VSNPP_20260503_20260506_7D_GOM_SSTN.nc`) from seashell and from the pgs
  `MEAN_7D_*` folders. They duplicated the end date of a full week, so
  ERDDAP refused to load moda_oc_7d_gom/seus, vsnpp_oc_7d_seus and
  vsnpp_sstn_7d_gom/seus ("AxisVariable=time has tied values").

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

Also check the local disks the pipeline needs (`moda/config.py`
REQUIRED_MOUNTS; the stage scripts refuse to run without them):
```bash
df -h /mnt/bay2 /mnt/bay3 /mnt/bay4
```
Nothing else to do for the new pipeline: locks are flock (released when a
process dies), partial outputs are `.part` files that are rewritten, and the
nightly run's windows (finals over months, NRT 60 days) fill any missed
nights on its next run. Optionally run it by hand once mounts are OK:
`/usr/bin/python3 moda/nightly.py` (takes ~1 h after a gap).

Planned: power shutdown Wednesday 2027-01-06, ~24 h (user 2026-12-28).
Don't start long runs after 2027-01-04; check that no backfill is running
the day before.

Known nuisance: `~/.bashrc` line 15 points at `/opt/ocssw/--git-base`
(does not exist); should be `export OCSSWROOT=/opt/ocssw`.

# OC_PROCESS_vPY — Python ocean color processing scheme (IMaRS)

Python re-implementation of the IMaRS dashboard OC processing scheme
(see `DB_vpy_notes.md`, `DB_vpy_Outline.md`). Code dir: `/srv/yin/dotis/DB_files/DB_vpy`
(cloned from github.com/dotis/OC_PROCESS_vPY).

All shell snippets assume you are in the code directory:

```bash
cd /srv/yin/dotis/DB_files/DB_vpy
```

## 1. L2 data fetching (NASA CMR)

Fetch MODIS-Aqua (and later VIIRS/PEACE) L2 files for a region/time window
directly from CMR. Final (science-quality) and NRT collections are both
supported. Reruns skip files already on disk (safe to repeat).

```bash
# OC, final, one month (writes manifest CSV into the output dir)
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc \
    --start 2025-06-01 --end 2025-06-30 \
    --outdir /srv/pgs/rois2/gom/L2_MODA_r2022/OC --workers 6

# OC, NRT (for the recent ~5-6 months until reprocessing catches up)
python3 scripts/fetch_l2_cmr.py --region gom --sensor moda --product oc_nrt \
    --start 2026-06-01 --end 2026-11-16 \
    --outdir /srv/pgs/rois2/gom/L2_MODA_r2022/OC --workers 6

# SST4: use --product sst4 (final) or sst4_nrt
# Dry run (count/volume only): add --dry-run
```

Automation wrappers (used by cron, see `cron_test.txt`):

```bash
bash scripts/monthly_l2_update.sh          # final (last month, L2_MONTHS_BACK to widen) + NRT refresh + purge
bash scripts/daily_l2_nrt.sh               # last 3 days of NRT + purge superseded NRT
```

NRT cleanup: `scripts/purge_superseded_nrt.py` deletes `*.NRT.nc` files whose
granule now exists as a final file (run automatically by both wrappers).

## 2. Daily gridded L3 (1-day mosaics) — OCSSW l2bin + l3mapgen

Builds daily regional maps with the standard OBPG chain and adds the xml
layers (ABI, STRAYLIGHT_MASK) in Python. Idempotent: existing days are
skipped, so any date range can be (re-)submitted safely.

```bash
# One day
python3 scripts/make_l3_1d.py --region gom --sensor moda --product oc \
    --date 2025-06-05

# A period (inclusive) — e.g. the June 2025 test month
python3 scripts/make_l3_1d.py --region gom --sensor moda --product oc \
    --start 2025-06-01 --end 2025-06-30

# SST4 (when ready: qual_max=1 to match the old gpt xml rule qual_sst4 < 2)
python3 scripts/make_l3_1d.py --region gom --sensor moda --product sst4 \
    --start 2025-06-01 --end 2025-06-30

# List what would be built without building: add --dry-run
```

Outputs (same filename convention as the old gpt archive):

| Dir | Content |
|---|---|
| `/srv/pgs/rois2/gom/L3_1D_moda_v2/OC/` | mapped daily `A20250605_GOM_OC_1D.nc` |

(The intermediate daily L3b is deleted after mapping; use `--keep-l3b` if a
binned copy is ever wanted for `l3bin` composites.)

Bands: `chlor_a, Kd_490, Rrs_667, nflh, par, ABI, STRAYLIGHT_MASK` + 1-D
`lat/lon`. Settings: `flaguse=LAND,CLDICE,HIGLINT`, OC `qual_max=2`,
SST4 `qual_max=1` (gpt xml rule `qual_sst4 < 2`); `l3mapgen` plate carree
1-km, `interp=area` (area interpolation avoids the speckle seen with
`nearest`). STRAYLIGHT-flagged data is NOT masked out of the products;
`STRAYLIGHT_MASK` (1 = bin filled only thanks to straylight observations)
is provided as a separate layer, as in the old gpt scheme.

### 2i. Climatologies (8-day + monthly) — `make_climatology.py`

From any stream's daily L3m archive, computes BOTH period types (one
archive scan per type, flat memory):
- **8-day**: 46 bins/year (DOY 1-8, 9-16, ..., 361-366; leap-safe) — the
  "weekly" climatologies used as the anomaly base for DAILY images
- **monthly**: 12 calendar months — anomaly base for monthly images
- Method: per bin, per pixel, sum/count of valid observations across ALL
  years of the base period -> mean (float32) + `nobs_<var>` count layer.
  Data layers only (STRAYLIGHT_MASK never averaged; ABI included).

**Base period is selectable** (`--start/--end`) and defaults to
**Jan 1 of the first COMPLETE archive year .. Dec 31 of the last complete
year** (MODIS-Aqua -> 2003-01-01..2025-12-31; partial edge years excluded
so every bin draws from the same years -> complete anomalies). The chosen
period is stamped in each file (`base_period_start/end`).

Outputs: `/srv/pgs/rois2/<region>/L3_CLIM_<sensor>_v2/<sfx>/`
`A_GOM_OC_8D_CLIM_001..046.nc`, `A_GOM_OC_MO_CLIM_01..12.nc`
(DOY window / month in global attrs). Smoke-tested on the partial MODIS
OC archive (2020-2022 base, bins 8-9: chlor_a median nobs 9/24).

```bash
python3 scripts/make_climatology.py --region gom --sensor moda --product oc
python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
    --start 2003-01-01 --end 2020-12-31          # explicit base period
python3 scripts/make_climatology.py --region gom --sensor moda --product oc \
    --period 8d --bins 8,9                        # subset (testing)
```

Next: 8D/monthly COMPOSITES (means of ~8/~30 dailies within one year) and
anomalies (daily - 8D clim, 8D - 8D clim, monthly - MO clim).

### 2j. Climatologies, composites, anomalies (value-added)

Full chain built on the standardized daily grids; all metadata mirrors the
legacy USF IMaRS files (`Region`, `Sensor`, `Level2 file version`,
`LatLon Limits`, `Contact = Dan Otis - dotis@usf.edu`, ...). The legacy
MEAN_7D flow used per-pixel medians on the old gpt grid; the new flow uses
**means** on the OBPG grids and **8-day periods** (46 DOY bins/year,
leap-safe) aligned with OBPG.

**Base periods are sensor-dependent** (`SENSOR_CLIM_PERIOD` in
`make_climatology.py`); user decision: **MODIS = 2003-2022** (avoids the
degraded later years). Sensors without an entry auto-detect complete
archive years (Jan 1 of first full year .. Dec 31 of last full year).
Complete years are required so every bin draws the same set of years.

1. **Climatologies** — `make_climatology.py` (see 2i): 46 8-day bins +
   12 months, mean + `nobs_<var>` per pixel. Outputs:
   `L3_CLIM_<sensor>_v2/<sfx>/clim_<y0>_<y1>/` (subdir per base period).
2. **8D / monthly composites** — `make_composites.py`: mean of the
   window's dailies, packaged with the matching climatology slice and the
   anomaly (mean - clim) — the legacy-file layout
   (`<var>_mean`, `<var>_clim`, `<var>_anom`):
   - `MEAN_8D_<key>/<sfx>/MODA_20210226_20210305_8D_GOM_OC.nc`
   - `MEAN_MO_<key>/<sfx>/MODA_202108_MO_GOM_OC.nc`
   Sensor keys: MODA, VSNPP, JAPS1, PACE_OCI, OLCIS3A/B.
3. **Daily anomalies** — `add_daily_anom.py`: injects `<var>_clim` +
   `<var>_anom` (vs the file-date's 8-day climatology window) into each
   daily L3m file, matching the legacy 1D packages. Files are REWRITTEN
   from scratch in /tmp then moved back (netCDF4-python here cannot
   delete variables, so in-place edits can never remove stale layers).
   Idempotent via a stamped `Climatology base period` global attr: files
   stamped with a different period get rewritten automatically. Also
   accepts `--dirs` to process regional-subset daily trees.

All three are value-added (not served by NASA). Smoke-tested on the
partial MODIS OC archive: 8D window 2021-02-26..03-05 and monthly 2021-08
(chlor_a anomalies vs the test 2020-2022 clim set), plus daily injection
on 3 files. NOTE: 3 test dailies (2021-02-26..28) carry 2020-2022-stamped
layers incl. harmless stray STRAYLIGHT_MASK_clim/_anom; they will be
rewritten when the real 2003-2022 set is built.

### 2k. Nightly automation (STAGED, not active)

`scripts/nightly_update.sh` — the nightly dashboard chain for one stream:
1. fetch recent NRT L2 (3 days) + purge superseded
2. daily L3 for yesterday (final preferred over NRT)
3. daily `<var>_clim`/`<var>_anom` injection (stamped, self-healing)
4. regional subsets for yesterday (built AFTER injection so they inherit
   the layers)
5. on 8-day window end (yesterday = window end): 8D composite + anomaly
6. on month end: monthly composite + anomaly
7. location time-series update (GOM, MBON_SFER, SEUS_MBON groups via
   `extract_ts.py --update`: incremental, reads only the last ~2 weeks
   of dailies and merges over the existing CSVs; SEUS joins when its
   L3 rebuild lands)
Climatologies are NOT rebuilt nightly (they change only when the base
period is re-decided). All steps idempotent, so re-runs/backfills are
safe. NOTE: if a late-arriving granule lands after a window-end or
month-end composite was built, just re-run make_composites.py for that
window manually (it always rewrites its output files). `cron_test.txt` is updated with the nightly entry (07:00) ahead of
the monthly L2 final-upgrade (06:00, 1st) so rebuilt days pick up finals
the same morning; rsync to seashell at 10:15. Activation gate: only after
the sequencer finishes and the 2003-2022 climatology is built. New
sensors (PACE/S3/VIIRS-SEUS) get blocks added as their streams come
online; SNPP is static (no nightly step).


```bash
python3 scripts/make_climatology.py --region gom --sensor moda --product oc   # uses 2003-2022
python3 scripts/make_composites.py --region gom --sensor moda --product oc \
    --start 2003-01-01 --end 2022-12-31
python3 scripts/add_daily_anom.py --region gom --sensor moda --product oc
```

### 2l. Location time-series extraction — `extract_ts.py`

Extracts daily per-location time series from a stream's daily L3m files,
mirroring the legacy MATLAB `csv_ts_data` output (same dir, same names).

**Locations:** geojson in `/srv/yin/dotis/DB_files/DB_v24/loc_files/<group>/`;
4 groups:
| group | locations | grid | output dir |
|---|---|---|---|
| GOM | 77 files (polygons + points) | gom (1-km) | `gom/csv_ts_data/data` |
| SEUS | 18 numbered polygons | seus (pending L3) | `seus/csv_ts_data/data` |
| MBON_SFER | 1 MultiPoint file = **158 points** | gom | `gom/csv_ts_data/data` |
| SEUS_MBON | 7 polygons (Keys/WFS) | gom | `gom/csv_ts_data/data` |

**Rules:**
- Point/MultiPoint locations: mean of the **3x3 pixel box** around the
  nearest pixel; polygons: mean over pixels whose center is inside
- **Straylight mask applied**: pixels flagged `STRAYLIGHT_MASK==1` in the
  daily file are excluded
- `climatology`/`anomaly` columns come from the daily `<var>_clim` /
  `<var>_anom` layers (present after `add_daily_anom.py`); NaN until then

**Output CSV columns** (`<GROUP>_<var>_TS_MODA_daily_<loc>.csv`):
`Time,mean,climatology,anomaly,stdev,cov,numobs,npix` — dates
`MM-DD-YYYYT00:00:00Z` (US order, matching the legacy MATLAB files),
NaN fill. One file per product per location.
stdev/cov/numobs are the PER-DAY spatial statistics of the valid
(straylight-masked) pixels; npix is the total footprint size (9 for a
3x3 box, more for polygons) so valid fraction = numobs/npix. QUALITY
RULE: days with valid fraction < 25% are left OUT of the time series
(mean/std/cov blanked; counts stay visible). Products: chlor_a, Kd_490,
Rrs_667, nflh, par, ABI (nflh/par are new additions to the legacy set).
ERDDAP caveat: the legacy DD-MM-YYYY date format may need an explicit
time format in datasets.xml (or we switch the new files to ISO when the
ERDDAP config is written).

**Metrics summary** per group (`<GROUP>_MODA_daily_metrics.csv`):
`loc,var,nobs,mean,std,cov,first,last` — mean is the geometric mean of
the daily means for chlor_a (consistent with the composites), arithmetic
otherwise; cov = std/mean.

NOTE 2026-12-01: a 19-day-window TEST extraction wrote 468 stub CSVs into
the live gom dir, clobbering the legacy full-record files (468 stubs;
the MATLAB flow restored 28 ABI files afterwards). The full-era extraction
replaces every stub once the OC re-rebuild + daily injection complete.
Staging/test extractions go to `csv_ts_data_v2/data` (via `--out`).

```bash
python3 scripts/extract_ts.py --group GOM
python3 scripts/extract_ts.py --group MBON_SFER
python3 scripts/extract_ts.py --group GOM --vars ABI --out /tmp/ts_test
```

### 2f. PACE OCI daily L3 (AOP + BGC v3.2)

Uses the side-by-side OCSSW 8.2.3 (tag V2026.6) at `/srv/yin/dotis/ocssw_pace`
(installed 2026-11-18; the MODIS install `/opt/ocssw` is untouched). The new
layout has no `OCSSW_bash.env` — set `OCDATAROOT=<root>/share` (data in
`share/`). The old l2bin failed on PACE's hyperspectral 3-D `Rrs`
(band_index dimension error); 8.2.3 bins it fine.

```bash
python3 scripts/make_l3_1d.py --region florida --sensor pace --product aop --date 2025-06-05
python3 scripts/make_l3_1d.py --region florida --sensor pace --product bgc --date 2025-06-05
```

Outputs: `/srv/pgs/rois2/<region>/L3_1D_pace_v2/OC_AOP|OC_BGC/`
`P20250605_<REGION>_OC_AOP_1D.nc` (172 Rrs_<wl> vars + nflh, ~16 MB/day;
user decision: keep all hyperspectral bands) and
`P20250605_<REGION>_OC_BGC_1D.nc` (chlor_a, carbon_phyto, pic, poc; no _unc;
~0.6 MB/day). Same `flaguse=LAND,CLDICE,HIGLINT`, `qual_max=2`, OBPG grid,
`interp=area`. STRAYLIGHT_MASK/ABI are OC-only layers (not built for PACE).

### 2g. Sentinel-3 OLCI daily L3 (sfl AOI, OB.DAAC EFR)

Sentinel-3 A/B L2 OC comes from **OB.DAAC** (not ESA), collection
`OLCIS3{A,B}_L2_EFR_OC` (2022.0 reprocessing; NRT variants exist).
**S3C is not yet distributed by OB.DAAC** (checked 2026-11-18) — add a
`s3c` sensor entry (same spec as s3a/s3b) when it appears.

New AOI directory `/srv/pgs/rois2/sfl/` (south florida; same extent as
florida for now, 24-31N -89..-78.5). Existing OB.DAAC S3 L2 files in
`florida/L2_OLCIS3{A,B}_R2022_0/OC/` are copied (rsync --ignore-existing)
into `sfl/L2_s3{a,b}_r2022/OC/` — florida itself is left untouched for the
legacy MATLAB flow.

**S3 uses its own finer grid** (native OLCI is 300 m):
- l2bin at `resolution=Q` (250-m bins; 300 m is not a bin option)
- l3mapgen at `resolution=0.3km` = true 300-m plate carree
  (2597 x 3896 px over the sfl box; grid corner 24.0013N -88.9986E)
- OBPG OLCI OC L2 carries chlor_a, Kd_490 (mapped name `Kd490`, renamed to
  `Kd_490` in the final file), aot_865, angstrom, Rrs at 12 bands. NO nflh,
  so NO ABI layer. STRAYLIGHT_MASK IS built (stray pass, chlor_a-based).
- Daily products kept: chlor_a, Kd_490, Rrs_560, Rrs_674, STRAYLIGHT_MASK
- Same `flaguse=LAND,CLDICE,HIGLINT`, `qual_max=2`

```bash
python3 scripts/make_l3_1d.py --region sfl --sensor s3b --product oc --date 2024-03-12
python3 scripts/make_l3_1d.py --region sfl --sensor s3a --product oc --start 2025-06-01 --end 2025-06-30
```

Output: `/srv/pgs/rois2/sfl/L3_1D_s3{a,b}_v2/OC/S3{A,B}20240312_SFL_OC_1D.nc`
(~1-15 MB/day). Verified 2024-03-12 (99,406 bins, 1 granule, 6 min/day at
n_in=1). CMR gotcha: the S3B EFR_OC collections have an ingestion GAP
2025-05-27..2025-06-26 (both final and NRT; matches the gap in the legacy
florida archive) — those days can only come from OB.DAAC directly if ever
re-ingested. Fetch: `scripts/fetch_s3_v1.sh` (copy existing + finals +
NRT tail + purge).

GOTCHA: OLCI bundle needed for OCSSW (`--olcis3a --olcis3b` on the
installer; data in `share/olci/{s3a,s3b}/`).

### 2h. VIIRS daily L3 (SNPP static + NOAA-20; full GOM + SEUS only)

Collections: `VIIRSN_L2_OC` (C3388381264-OB_CLOUD, v2022.0) and
`VIIRSJ1_L2_OC` (C3396928899-OB_CLOUD), plus NRT variants. **SNPP is
defunct -> static archive** (one-time fetch of finals + historical NRT
gap-fill; no recurring updates). **NOAA-20 (japs1) is active** and gets
finals + NRT tail; recurring updates move into `monthly_l2_update.sh`
when cron is activated. VIIRSJ2 (NOAA-21, v2025.0) exists on OB.DAAC —
add a `japs2` sensor when wanted.

AOIs: full GOM and SEUS. GOM archives are new
(`{gom,seus}` -> `/srv/pgs/rois2/gom/L2_{snpp,japs1}_r2022/OC/`);
**SEUS reuses the legacy MATLAB-flow archives in place**
(`L2_VSNPP_r2022/OC`, `L2_JPSS1_r2022/OC` — OBPG-cut `.x` granules, same
v2022.0 processing; mapped via `L2DIR_OVERRIDE`). The `.x` suffix means
the granule was cut (sub-setted) by OBPG. The fetcher's skip-existing
recognizes `.x` twins so legacy coverage is never re-downloaded, and
`day_inputs` dedupes per granule: standard final > .x cut > NRT.
VIIRS TEA links ARE Earthdata-gated (unlike MODIS/PACE OC) — the fetcher's
URS session covers them (verified with a direct download).

**Own finer grid (native VIIRS is 750 m):**
- l2bin at `resolution=H` (0.5-km bins; finer than native, no loss)
- l3mapgen at `resolution=0.75km` = true 750-m plate carree
  (1930 x 2894 px over the GOM box)
- VIIRS OC L2 products: chlor_a, Kd_490, Rrs at 410/443/486/551/671,
  par, pic, poc, aot_862, angstrom. **NO nflh -> NO ABI layer.**
  NOTE: JPSS-1's NIR band is Rrs_667 (SNPP is Rrs_671).
- Daily products kept: chlor_a, Kd_490, Rrs_671, par, STRAYLIGHT_MASK
  (stray pass is chlor_a-based, as for S3)
- Same `flaguse=LAND,CLDICE,HIGLINT`, `qual_max=2`
- File naming: `SNPP_VIIRS.*.L2.OC.nc` / `JPSS1_VIIRS.*.L2.OC.nc`;
  daily outputs `V20250601_GOM_OC_1D.nc` / `J...`

```bash
python3 scripts/make_l3_1d.py --region gom --sensor snpp --product oc --date 2025-06-02
python3 scripts/make_l3_1d.py --region seus --sensor japs1 --product oc --start 2025-06-01 --end 2025-06-30
```

Verified single-granule chain 2025-06-02 (SNPP 18:36 UTC granule, 371 bins,
1930x2894 grid). Fetch: `scripts/fetch_viirs_v1.sh [REGION...]` (SNPP
static + J1 finals/NRT + purge; GOM = new dirs, SEUS = legacy dirs) plus
`scripts/fetch_moda_seus.sh` (SEUS MODIS OC gap-fill; the legacy .x
archive covers 2002-2025-06). Sequencer: VIIRS GOM = phases 7-8, SEUS
(MODIS + SNPP + NOAA-20) = phases 9-10, last per user ordering.

PACE GOTCHA (still applies): the OCI `l2bin_defaults.par` default flaguse
masks essentially ALL PACE pixels (`total_filled_bins: 0`) — always pass
`flaguse` explicitly. Minor: the bins-count probe reports -1 for AOP
(l3b variable-name lookup); harmless.



SST policy (validated against the old gpt files for 2025-06-05):
- **SST4 = nighttime only.** Daytime granules are dropped (local-solar-time
  rule over the ROI: keep granules whose start is < 06:00 or >= 18:00
  local). Output bands: `sst4` only. Values match the old gpt files
  (point probes agree within ~0.1-0.3 C).
- **Daytime SST (11-um `MODISA_L2_SST`, `qual_max=1`)** is planned for the
  primary-productivity calculation (VGPM); daytime SST L2s were never
  archived in the old scheme, so they will be fetched via CMR
  (`--product sst` in the fetcher). Not implemented in the driver yet.


Runtime: ~65 s/day (2-pass l2bin for the straylight layer + l3mapgen).

## 2e. Regional daily subsets (for ERDDAP)

The GOM daily files are NOT served on ERDDAP; the served streams are
regional subsets. New subset files share the standardized OBPG grid of the
GOM dailies (crops, no re-binning) — decided 2026-11-18: standardize grids,
which means new ERDDAP datasetIDs (the historical florida files use the old
gpt 0.009088-deg grid and include _clim/_anom layers; those legacy datasets
continue from the MATLAB flow until the python pipeline adds clim/anom).

```bash
python3 scripts/make_region_subset.py --region florida --start 2025-06-01 --end 2025-06-30
python3 scripts/make_region_subset.py --region nwgom  --start 2025-06-01 --end 2025-06-30
```

Outputs: `/srv/pgs/rois2/<region>/L3_1D_moda_v2/OC/A20250605_<FL|NWGOM>_OC_1D.nc`
(same bands as the GOM daily; grid cropped to the region bounds).


The daily files are written to be ERDDAP-safe (the old gpt files were NOT:
they used SNAP's 2-D lat/lon arrays, which ERDDAP cannot treat as grid axes):

- 1-D coordinate variables `lat(nlat)`, `lon(nlon)` with `units`
  (degrees_north/degrees_east); the 2-D data variables sit on `('lat','lon')`
- `_FillValue` set at variable creation; OBPG-style packed int16 with
  `scale_factor`/`add_offset` for Kd_490/Rrs_667/nflh/par
- global `title`/`product_name` = the file name; `Conventions = CF-1.6 ACDD-1.3`
- no palette/rgb leftovers, no unused dimensions

Verified with netCDF4 + xarray reads on the rebuilt files. For the ERDDAP
server, add a dataset per product stream with a datasets.xml
fragment of the form:

```xml
<dataset name="GOM MODIS-Aqua L3 1D OC" datasetID="gom_moda_oc_1d" active="true">
    <dataset type="EDDGridFromFiles" active="true">
        <fileDir>/srv/pgs/rois2/gom/L3_1D_moda_v2/OC/</fileDir>
        <recursive>false</recursive>
        <fileNameRegex>.*\.nc</fileNameRegex>
        <metadata from="file"/>
        <sortedGridSourceFiles>...see ERDDAP docs...</sortedGridSourceFiles>
    </dataset>
</dataset>
```

(eddable via ERDDAP's GenerateDatasetsXml on the server; the key point is
that the files themselves are now structurally valid.)

## 3. ERDDAP compatibility

The daily files are written to be ERDDAP-safe (the old gpt files were NOT:
they used SNAP's 2-D lat/lon arrays, which ERDDAP cannot treat as grid axes):

- 1-D coordinate variables `lat(nlat)`, `lon(nlon)` with `units`
  (degrees_north/degrees_east); the 2-D data variables sit on `('lat','lon')`
- `_FillValue` set at variable creation; OBPG-style packed int16 with
  `scale_factor`/`add_offset` for Kd_490/Rrs_667/nflh/par
- global `title`/`product_name` = the file name; `Conventions = CF-1.6 ACDD-1.3`
- no palette/rgb leftovers, no unused dimensions

Note: only regional SUBSETS are served (see 2e); the full GOM daily archive
is internal. The old gpt-based florida dataset (`moda_oc_1d_fl`) continues
from the MATLAB flow; new-grid subsets will get new datasetIDs.

## 3b. Utilities

```bash
python3 scripts/cmr_lookup.py "MODIS AQUA L2 ocean color"   # find CMR collection ids
python3 scripts/compare_l3.py --gpt <gpt_file.nc> --ocssw <l3m.nc> --png out.png
python3 scripts/check_pipeline.py --email dotis@usf.edu --json work/status/pipeline_status.json
```

`check_pipeline.py` — daily health diagnostics (cron-friendly, exit 0/1/2):
L2-granule freshness per stream (filename dates, no CIFS mtime scan),
daily L3 + subset freshness and missing recent days, climatology set
presence, 8D/MO composite ages, nightly-log failure scan, disk space.
Probes the /srv/pgs CIFS mount FIRST with a subprocess timeout (a dead
mount hangs all I/O) and fails fast with a single clear message. Optional
`--erddap URL` probes served datasets; `--email` sends the report (SMTP
relay via `$PIPELINE_SMTP` or localhost, sendmail fallback). Streams not
yet built report INFO and never fail the run; SNPP (static) is never
age-alarmed.

## 6. Server load sequencing (updated 2026-12-03)

Per user: one heavy phase at a time, **one sensor at a time, correctness
first**. Sensor priority (2026-12-03): **MODIS -> PACE -> NOAA-20 ->
S3 -> SNPP** (S3 not critical — flows ESA->NASA with high latency;
SNPP is static/non-operational, lowest priority).

**MODIS nail-down (RUNNING):** `scripts/moda_naildown2.sh` detached
(`work/logs/moda_naildown.log`), rebuilding the MODIS GOM OC chain
end-to-end with the verified writer; 4 workers (IT flagged RAM pressure;
the box also hosts other groups' jobs — florida_h3.run holds 20 GB):
0. delete corrupted artifacts (packed-int16 collapse bug, 2026-12-03)
1. full OC daily rebuild (4 workers, ~3 days)
2. regional subsets (florida, nwgom)
3. daily clim/anom injection (full era)
4. OC climatology (2003-2022)
5. 8D + monthly composites
6. location TS (GOM, MBON_SFER, SEUS_MBON)
7. acceptance: REACH S21 legacy-vs-new comparisons for ABI, chlor_a,
   Kd_490, nflh, Rrs_667 (watcher fires them when the chain ends)

Then per sensor in priority order: value-added chain + acceptance gate.
PACE aop/bgc L3 already built; needs its clim/composites/TS. NOAA-20 L3
partially built (killed mid-rebuild for the MODIS nail-down; idempotent
rerun). S3 L3 built; needs its chain. SNPP L3 has gaps (crashed worker
chunk); static so it waits. SEUS MODIS L3 rebuild (killed in the
Nov-22 mount outage) slots in with the SEUS work.

Nightly automation (STAGED): **12:00 UTC** — ~12 h after the preceding
UTC day ends, guaranteeing the latest L2 granules are posted before the
fetch; plus a freshness gate (skip the day if zero granules) and a
3-day self-heal window so late-posted granules are caught on later
nights. rsync to seashell follows at 14:15. Target: complete system by
early January, cron activation + observed nightly runs first.

Every phase is idempotent; restart the script any time. Paused fetch
processes were killed with explicit PIDs (rsync partial copies are
re-copied on resume — fetch_s3_v1.sh no longer uses --ignore-existing).

## 7. Status / task list (DB_vpy_Outline.md)

- [x] 1. Fetch L2 from OB.DAAC via CMR (MODIS-Aqua OC + SST4, GOM; final+NRT; monthly/daily automation)
- [x] 2a. Daily gridded L3 via OCSSW (June 2025 test month + June 24 verified)
- [x] 2c-1. SST4 daily L3: night-only policy validated vs old files (2025-06-05 test;
      `qual_max=1`; daytime granules dropped by local-solar-time rule)
- [ ] 2b. Full GOM L3 1D OC rebuild (2002-07-04..2026-11-16, RUNNING in background,
      ~8,900 days over 6 parallel workers; no L3b kept)
- [ ] 2c-2. Full SST4 L3 1D rebuild (after 2b; driver ready)
- [ ] 2d. Daytime SST (11-um) L3 for primary productivity (fetch MODISA_L2_SST via
      CMR; driver product entry exists; needs daytime filter + test) — deferred
- [x] 2e. Regional subset daily files (florida/nwgom crops of the GOM daily,
      standardized OBPG grid; tested for 2025-06-05)
- [ ] 4. PACE OCI daily L3 (aop + bgc) — driver READY and verified for single
      days (2025-06-05: AOP 172 Rrs bands + nflh; BGC chlor_a/carbon_phyto/
      pic/poc); full rebuild once the v3.2 L2 fetch finishes
- [ ] 3c. Location time-series extraction (GOM/SEUS/MBON_SFER/SEUS_MBON;
      straylight-masked daily means + clim/anom columns + per-group metrics)
      — extractor ready; full run gated on OC re-rebuild + injection
- [ ] 4d. VIIRS daily L3 (snpp static + japs1; full GOM + SEUS; 750-m grid:
      l2bin H -> l3mapgen 0.75km; no nflh -> no ABI) — chain verified,
      fetch + rebuild queued as sequencer phases 7-8
- [ ] 4a. Anomalies
- [ ] 5. 8-day and monthly means (plan: `l3bin` on the kept daily L3b files)
- [ ] 6. Output to ERDDAP
- [ ] 7. Automation (cron; draft in `cron_test.txt`, not yet installed)

## 8. Key decisions & gotchas (see work/compare_20250605/REPORT.md for the full test)

- OCSSW chain reproduces the official OB.DAAC daily product (masking verified
  against the official 4-km L3m/L3b for 2025-06-05). gpt agrees too.
- The old `L3_1D_MODA` files differ from new ones mainly because the old 2025
  files were built from **NRT subscription L2s** (l2gen 9.11, forecast ancillary)
  while new ones use **final v2022.0 L2s** (l2gen 10.2, MERRA-2, new LUTs).
- l2bin: multi-file input must use a text file list (`ifile=flist.txt`);
  product names are capitalized in v2022.0 files (`Kd_490`, `Rrs_667`).
- l3mapgen: `resolution` needs units (`1km`); regional bounds must be given
  explicitly (`north/south/east/west`) because l2bin does not write them into
  the L3b metadata.
- OB_CLOUD (MODIS OC) vs OB_DAAC (MODIS SST) download links differ; the
  fetcher handles both (Earthdata session via `~/.netrc` + `~/.urs_cookies`).
- CMR final collections lag NRT by ~5-6 months; NRT files are purged
  automatically as final versions arrive.
- netCDF4-python in this environment silently fails to DELETE variables
  (verified on a minimal file); the L3 driver therefore never deletes -
  it writes the final file from scratch with only the wanted variables.
- HDF5 metadata edits (variable deletes, attr changes) are unreliable
  directly over the CIFS /srv/pgs mount; the L3 driver does all netCDF
  editing on the local /tmp workdir and only copies finished files to
  /srv/pgs. If /srv/pgs shows ghosts/stale listings again, ask the admin
  to check the SMB export's oplock/lease and caching settings.

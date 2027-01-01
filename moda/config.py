"""
config.py - Settings for the MODIS-Aqua Gulf of Mexico pipeline (new scheme).

Every processing choice here was decided 2026-12-07 (see README section 3).
Change values here, not inside the stage scripts.
"""
import os
import shutil

# ---------------------------------------------------------------- region / grid
REGION = "GOM"
BOX = dict(west=-98.0, south=18.0, east=-78.5, north=31.0)
MAP_RESOLUTION = "1km"          # l3mapgen plate carree, 1/96 degree

# /srv/pgs is a remote CIFS share (another campus) that has failed before.
# Processing therefore runs from LOCAL disks only; /srv/pgs is a copy that
# is updated whenever it is reachable (decided 2026-12-08).

# ---------------------------------------------------------------- inputs
# Shared L2 folders on /srv/pgs (MATLAB flow uses them; read-only for us,
# we never delete/rename files we did not download) ...
PGS_ROOT = "/srv/pgs/rois2/gom"
SHARED_L2_DIRS = {
    "r2022_OC": f"{PGS_ROOT}/L2_MODA_r2022/OC",   # archive (.x cut, finals, NRT)
    "sub": f"{PGS_ROOT}/L2_MODA_sub",             # MATLAB's subscription (NRT)
}
# ... mirrored (add-only rsync) to the local SSD, which processing reads.
LOCAL_L2_ROOT = "/mnt/bay3/gom/L2_moda_local"
L2_DIRS = [f"{LOCAL_L2_ROOT}/{k}" for k in SHARED_L2_DIRS]

# Per-sensor L2 sources and local mirrors (used by sync_l2_local.py and
# update_l2_reprocessed.py). VIIRS-SNPP: L2 only for now (no L3 yet; user,
# 2026-12-13). VIIRS has no nflh, so no ABI.
# product: L2 file-name token (.L2.<product>.); check_var: variable read to
# validate a file; archive: key of the archive folder (updated in place by
# update_l2_reprocessed.py); fill_skip: CMR DayNightFlag values NOT gap-filled.
SENSORS = {
    "moda": dict(prefix="AQUA_MODIS", collection="C3380708980-OB_CLOUD",  # MODISA_L2_OC
                 nrt_collection="C3380708978-OB_CLOUD",                   # MODISA_L2_OC_NRT
                 product="OC", check_var="chlor_a", archive="r2022_OC",
                 fill_skip=("Night",),
                 shared=SHARED_L2_DIRS, local_root=LOCAL_L2_ROOT),
    "vsnpp": dict(prefix="SNPP_VIIRS", collection="C3388381264-OB_CLOUD",  # VIIRSN_L2_OC
                  nrt_collection="C3388381281-OB_CLOUD",                   # VIIRSN_L2_OC_NRT
                  product="OC", check_var="chlor_a", archive="r2022_OC",
                  fill_skip=("Night",),
                  shared={"r2022_OC": f"{PGS_ROOT}/L2_VSNPP_r2022/OC",
                          "sub": f"{PGS_ROOT}/L2_VSNPP_sub"},
                  # local copy deleted 2026-12-19 (record closed; all files on pgs,
                  # verified). For a rebuild: moda/sync_l2_local.py --sensor vsnpp.
                  local_root="/mnt/bay4/gom/L2_vsnpp_local"),
    # MODIS-Aqua SST4 (4 um, night only; user 2026-12-15). Still R2019.0 at
    # NASA; collection is on OB_DAAC (not OB_CLOUD). The MATLAB subscription
    # folder mixes OC and SST4; only *.L2.SST4* files are mirrored.
    "moda_sst4": dict(prefix="AQUA_MODIS", collection="C1615905764-OB_DAAC",  # MODISA_L2_SST4
                      nrt_collection="C1641945453-OB_DAAC",                   # MODISA_L2_SST4_NRT
                      product="SST4", check_var="sst4", archive="r2022_SST4",
                      fill_skip=("Day",),
                      shared={"r2022_SST4": f"{PGS_ROOT}/L2_MODA_r2022/SST4",
                              "sub": f"{PGS_ROOT}/L2_MODA_sub"},
                      local_root="/mnt/bay3/gom/L2_moda_sst4_local"),  # SSD; moved back from bay4 2026-12-19 (bay4 = outputs only)
    # VIIRS-SNPP night SST (user 2026-12-16: set up like MODIS SST4, night
    # only). NASA L2 SST (11 um; R2019 files, collection version 2016.2),
    # the product the legacy SSTN files used (SNAP mosaic, qual_sst < 2).
    "vsnpp_sstn": dict(prefix="SNPP_VIIRS", collection="C1658475743-OB_DAAC",  # VIIRSN_L2_SST
                       nrt_collection="C1658475742-OB_DAAC",                   # VIIRSN_L2_SST_NRT
                       product="SST", check_var="sst", archive="r2022_SSTN",
                       fill_skip=("Day",),
                       shared={"r2022_SSTN": f"{PGS_ROOT}/L2_VSNPP_r2022/SSTN",
                               "sub": f"{PGS_ROOT}/L2_VSNPP_sub/SSTN"},
                       # local copy deleted 2026-12-19 (record closed; all files on
                       # pgs, verified). For a rebuild: moda/sync_l2_local.py --sensor vsnpp_sstn.
                       local_root="/mnt/bay4/gom/L2_vsnpp_sstn_local"),
}

# ---------------------------------------------------------------- outputs
MASTER_ROOT = "/mnt/bay4/gom"                        # local master (16 TB)
MASTER_DAILY_DIR = f"{MASTER_ROOT}/L3_1D_moda_v2/OC"
FAST_ROOT = "/mnt/bay3/gom"                          # SSD working copy
FAST_DAILY_DIR = f"{FAST_ROOT}/L3_1D_moda_v2/OC"
DAILY_DIR = f"{PGS_ROOT}/L3_1D_moda_v2/OC"           # published copy on pgs
STATE_DIR = f"{FAST_ROOT}/state_moda_v2/daily"       # one JSON per day
SCRATCH_ROOT = "/mnt/bay2/scratch_moda_v2"           # SSD scratch for OCSSW
REQUIRED_MOUNTS = ["/mnt/bay2", "/mnt/bay3", "/mnt/bay4"]   # NOT /srv/pgs

CODE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(CODE_DIR, "work", "logs")
LOCK_DIR = os.path.join(CODE_DIR, "work", "locks")

# ---------------------------------------------------------------- OCSSW
OCSSWROOT = "/srv/yin/dotis/ocssw_pace"              # 8.2.3, tag V2026.6
OCDATAROOT = f"{OCSSWROOT}/share"

# ---------------------------------------------------------------- binning
FLAGUSE = "LAND,CLDICE,HIGLINT"                      # legacy mask (decision 3.1)
AREA_WEIGHTING = 3                                   # exact pixel polygon (3.3)
PRODUCTS = ["chlor_a", "Kd_490", "Rrs_667", "nflh", "par"]
# l2bin drops a pixel from ALL products of a pass when some products are
# invalid (tested 2012-06-14: chlor_a binned with nflh/Rrs_547 lost 0.8% of
# cells). So nflh + Rrs_547 (Rrs_547 only feeds ABI) get their own pass.
# par also gets its own pass with NASA's L3 PAR mask (no CLDICE): PAR is
# valid under cloud, and the NPP work needs all-sky daily PAR (user
# 2026-12-17). "main" still bins par (unchanged, so chlor_a/Kd/Rrs keep the
# validated pixel set) but the file's par comes from the "par" pass (later
# groups win in write_daily).
PAR_FLAGUSE = "LAND,NAVFAIL,FILTER,HIGLINT"          # = NASA L3m PAR l2_flag_names
PAR_COMMENT = (
    "All-sky daily PAR: binned in its own l2bin pass with flaguse="
    + PAR_FLAGUSE + " (as NASA's L3 PAR), so cloudy pixels are included. "
    "Other bands use flaguse=" + FLAGUSE + " (clear sky only).")
# nflh (and ABI, computed from nflh + Rrs_547 of the same pass) use NASA's
# L3 FLH mask (user 2026-12-19): with our 3 flags nflh was +11..+26% vs
# NASA 8D (r ~0.75), driven by straylight, high angles and atmospheric-
# correction warnings; with these 19 flags +0.2..+1.6%, r 0.96
# (pilot/nflh_flag_test.py), at ~10-25% fewer cells. chlor_a/Kd/Rrs keep
# FLAGUSE (they agree with NASA within ~1%).
FLH_FLAGUSE = ("ATMFAIL,LAND,HILT,HISATZEN,STRAYLIGHT,CLDICE,COCCOLITH,LOWLW,"
               "CHLWARN,CHLFAIL,NAVWARN,MAXAERITER,ATMWARN,HISOLZEN,NAVFAIL,"
               "FILTER,HIGLINT,PRODWARN,MODGLINT")    # = NASA L3m FLH l2_flag_names
FLH_COMMENT = (
    "Binned in its own l2bin pass with NASA's L3 FLH mask, flaguse="
    + FLH_FLAGUSE + " (nflh is very sensitive to straylight and imperfect "
    "atmospheric correction). Negative nflh is not valid: L2 pixels with "
    "nflh < 0 are excluded before binning (l2bin l3bprod nflh=0:100), as in "
    "NASA's current processing (R2022.0.3 and PACE: l2gen clamps negative "
    "nflh to 0 and flags PRODWARN, which this mask excludes). Other bands "
    "use flaguse=" + FLAGUSE + ".")
# Negative nflh is not valid (user 2027-01-01). Older MODIS L2 (R2022.0 for
# 2002-2021) still carries negative nflh (2-7% of daily L3 cells, to -0.5);
# R2022.0.3 (2022+), PACE and our OLCI l2gen clamp + PRODWARN. l2bin's range
# syntax drops those L2 pixels before binning (test 2018-08-15: 30,969
# negative cells -> 0, every cell >= 0 kept, mixed bins keep their positive
# pixels). Applied in every l2bin pass that bins nflh.
L2BIN_RANGE = {"nflh": "nflh=0:100"}


def l3bprod(prods):
    """l2bin l3bprod with value ranges (L2BIN_RANGE); l3mapgen takes plain names."""
    return ",".join(L2BIN_RANGE.get(p, p) for p in prods)


FLH_PASS_ID = FLH_FLAGUSE + " " + L2BIN_RANGE["nflh"]   # state marker for --flh-only


NFLH_VALID_MIN = -26470          # packed = +0.00005, OCSSW's own valid_min (negatives not valid, user 2027-01-01)
BIN_GROUPS = {"main": ["chlor_a", "Kd_490", "Rrs_667", "par"],
              "flh": ["nflh", "Rrs_547"],
              "par": ["par"]}
STRAY_PRODUCT = "chlor_a"                            # 3rd pass, +STRAYLIGHT
# STRAYLIGHT_MASK levels (user, 2026-12-07)
STRAY_CLEAN, STRAY_MIXED, STRAY_ONLY, STRAY_NODATA = 0, 1, 2, -1
# Written into every daily file (the mask is not a standard NASA product).
STRAY_DESCRIPTION = (
    "0 = clean: no STRAYLIGHT-flagged L2 pixel contributed to the cell. "
    "1 = mixed: both clean and STRAYLIGHT-flagged pixels contributed (the "
    "cell value differs from the clean-only value). "
    "2 = straylight only: every contributing pixel was STRAYLIGHT-flagged "
    "(no clean-only value exists). -1 (_FillValue) = no data.")
STRAY_METHOD = (
    "Cells are compared between two l2bin passes over the same L2 granules: "
    "pass A uses flaguse=" + FLAGUSE + " (the product bands); pass B adds "
    "STRAYLIGHT to flaguse (chlor_a only). Both use area_weighting=3, so each "
    "L2 pixel contributes to every 1-km bin its footprint overlaps, weighted "
    "by overlap area. A valid in A, missing in B -> 2; valid in both with "
    "relative chlor_a difference > 1e-5 -> 1; otherwise -> 0. Differs from "
    "the legacy (SNAP gpt nearest-neighbour) binary mask, where each cell "
    "took one pixel; level 2 corresponds most closely to legacy value 1.")
STRAY_USE = (
    "Product bands in daily files keep straylight-affected data. Derived "
    "products (8-day/monthly composites, climatologies, anomalies, location "
    "time series) exclude level 2 by default (except par, which straylight "
    "does not affect); level 1 is kept unless stated "
    "otherwise in the derived product's metadata.")

PIPELINE_VERSION = "moda_v2 2026-12"

def gom_day_night(t):
    """'Day' or 'Night' for a granule starting at t ('YYYYMMDDTHHMMSS', UTC)
    over the GOM box. Aqua and SNPP cross at ~13:30 / ~01:30 local, i.e.
    ~17-21 UTC (day) and ~05-10 UTC (night) here. Used instead of CMR's
    DayNightFlag, which is wrong for many SST granules Dec 2023 - 2024."""
    return "Night" if 2 <= int(t[9:11]) < 13 else "Day"


# ---------------------------------------------------------------- per-sensor OC daily
# make_daily_l3.py --sensor <key>. Same flag mask, straylight passes and grid
# for both sensors. VIIRS-SNPP: no nflh, so no flh pass and no ABI (user
# 2026-12-13); red band Rrs_671. Its dailies go to the *_snpp_v2 folders the
# earlier Python attempt used (same file names; old files overwritten as days
# are rebuilt, as for MODIS).
VSNPP_BANDS = ["chlor_a", "Kd_490", "Rrs_671", "par"]
OC_DAILY = {
    "moda": dict(name="MODIS-Aqua", prefix="AQUA_MODIS", letter="A",
                 l2_dirs=L2_DIRS, bin_groups=BIN_GROUPS, products=PRODUCTS,
                 abi=True, area_weighting=AREA_WEIGHTING,
                 # all-sky par pass: aw=2 (user 2026-12-17): ~20 s vs ~650 s/day
                 # at aw=3; 8 days 2007-08: median diff 0, coverage +0.2%.
                 par_area_weighting=2,
                 master=MASTER_DAILY_DIR, fast=FAST_DAILY_DIR, pgs=DAILY_DIR,
                 state=STATE_DIR, lock="daily_l3.lock"),
    "vsnpp": dict(name="VIIRS-SNPP", prefix="SNPP_VIIRS", letter="V",
                  l2_dirs=[f"{SENSORS['vsnpp']['local_root']}/{k}"
                           for k in SENSORS["vsnpp"]["shared"]],
                  bin_groups={"main": VSNPP_BANDS, "par": ["par"]},
                  products=VSNPP_BANDS,
                  # aw=2 (user 2026-12-15): aw=3 took 854 s vs 25 s per pass
                  # (750-m pixels); chlor_a median diff 0.12%, Kd/par 0%, same
                  # coverage. MODIS OC keeps aw=3.
                  abi=False, area_weighting=2,
                  master=f"{MASTER_ROOT}/L3_1D_snpp_v2/OC",
                  fast=f"{FAST_ROOT}/L3_1D_snpp_v2/OC",
                  pgs=f"{PGS_ROOT}/L3_1D_snpp_v2/OC",
                  state=f"{FAST_ROOT}/state_snpp_v2/daily",
                  lock="daily_l3_vsnpp.lock"),
}

# ---------------------------------------------------------------- SST4 daily
# Night 4-um SST (user 2026-12-15): quality 0-1 (best+good; legacy SNAP
# mosaic also used qual_sst4 < 2), night granules only, same 1-km grid as OC.
# A day = the UTC date of the granules (Gulf night passes are ~06-10 UTC, i.e.
# the local night ending on that date), as in the legacy files.
SST4_L2_DIRS = [f"{SENSORS['moda_sst4']['local_root']}/{k}"
                for k in SENSORS["moda_sst4"]["shared"]]
SST4_FLAGUSE = "LAND"                    # + qual_sst4 <= SST4_QUAL_MAX, night=1
SST4_QUAL_MAX = 1
# area_weighting=2 (approximate pixel footprint): tested 2026-12-14 vs 3
# (exact): same coverage, median |diff| 0.005 C, 99th pct 0.14 C, but ~13 s
# per day instead of ~600 s. 0 (pixel centre) leaves ~25% of cells empty.
SST4_AREA_WEIGHTING = 2
SST4_MASTER_DIR = f"{MASTER_ROOT}/L3_1D_moda_v2/SST4"
SST4_FAST_DIR = f"{FAST_ROOT}/L3_1D_moda_v2/SST4"
SST4_PGS_DIR = f"{PGS_ROOT}/L3_1D_moda_v2/SST4"
SST4_STATE_DIR = f"{FAST_ROOT}/state_moda_v2/daily_sst4"

# Night SST dailies, one profile per sensor (make_daily_sst4.py --sensor).
SST_DAILY = {
    "moda_sst4": dict(name="MODIS-Aqua", prefix="AQUA_MODIS", letter="A",
                      product="SST4", var="sst4", qual="qual_sst4",
                      title="MODIS-Aqua daily L3 night SST (4 um)",
                      tag="SST4", l2_dirs=SST4_L2_DIRS,
                      area_weighting=SST4_AREA_WEIGHTING,
                      master=SST4_MASTER_DIR, fast=SST4_FAST_DIR,
                      pgs=SST4_PGS_DIR, state=SST4_STATE_DIR,
                      lock="daily_sst4.lock"),
    # Output tag SSTN and letter V as the legacy V<ymd>_GOM_SSTN_1D.nc;
    # the variable keeps NASA's name "sst" (legacy called it "sstn").
    "vsnpp_sstn": dict(name="VIIRS-SNPP", prefix="SNPP_VIIRS", letter="V",
                       product="SST", var="sst", qual="qual_sst",
                       title="VIIRS-SNPP daily L3 night SST (11 um)",
                       tag="SSTN",
                       l2_dirs=[f"{SENSORS['vsnpp_sstn']['local_root']}/{k}"
                                for k in SENSORS["vsnpp_sstn"]["shared"]],
                       area_weighting=2,
                       master=f"{MASTER_ROOT}/L3_1D_snpp_v2/SSTN",
                       fast=f"{FAST_ROOT}/L3_1D_snpp_v2/SSTN",
                       pgs=f"{PGS_ROOT}/L3_1D_snpp_v2/SSTN",
                       state=f"{FAST_ROOT}/state_snpp_v2/daily_sstn",
                       lock="daily_sst_vsnpp.lock"),
}

# ---------------------------------------------------------------- nightly
# moda/nightly.py: CMR fetch + update (replaces the OBPG subscription folders).
# Windows in days back from yesterday. MODIS OC finals lag ~6-7 months
# (2026-12: newest final 2026-05-31), SST4 finals ~2 weeks, NRT ~1 day.
NIGHTLY_FINAL_DAYS_OC = 300
NIGHTLY_FINAL_DAYS_SST4 = 45
NIGHTLY_NRT_DAYS = 10
NIGHTLY_WORKERS = 8
NIGHTLY_STEP_TIMEOUT = 6 * 3600
NIGHTLY_STATUS = os.path.join(CODE_DIR, "work", "status", "nightly_last.json")

# ---------------------------------------------------------------- climatology
# Decided 2026-12-07/11/15 (README 3.5, 6b). Two sets: 8-day (fixed DOY bins
# 1-8, 9-16, ..., 361-366; used for daily AND 8-day composite anomalies) and
# monthly (monthly composites). Built from the daily files.
CLIM_BASE = (2003, 2022)                 # inclusive years
CLIM_BANDS = ["chlor_a", "Kd_490", "Rrs_667", "nflh", "par", "ABI"]
GEOMETRIC_BANDS = ["chlor_a", "Kd_490"]  # means in log10 space everywhere (user 2026-12-15)
CLIM_MIN_YEARS = 3       # clim mean set to fill where fewer years had data
CLIM_EXCLUDE_STRAY = [STRAY_ONLY]        # straylight level 2 not used
# ...except for these bands: straylight affects water-leaving radiance, not
# PAR, and NASA does not screen PAR for it (8-day test vs NASA 2026-12-17:
# dropping level 2 put all-sky PAR 2-3% low and lowered r; keeping it, 0-0.6%).
STRAY_EXEMPT_BANDS = ["par"]
STRAY_RULE = ("Daily values in STRAYLIGHT_MASK level 2 (straylight only) "
              "cells excluded, except for " + ", ".join(STRAY_EXEMPT_BANDS) +
              " (not affected by straylight; NASA does not screen it); "
              "level 1 (mixed) included.")
# ---------------------------------------------------------------- PACE daily (florida)
# Same 1/96 deg grid as MODIS (user 2026-12-25): the florida box edges are
# MODIS GOM grid lines, so the PACE grid is rows 0-671, cols 864-1775 of it.
# Same masking scheme as MODIS (user 2026-12-25): FLAGUSE for the products,
# NASA's FLH mask for nflh/ABI, 3-level STRAYLIGHT_MASK.
PACE_BOX = dict(west=-89.0, south=24.0, east=-79.5, north=31.0)
PACE_L2_ROOT = "/srv/pgs/rois2/florida/L2_pace_v2"
PACE_MASTER = "/mnt/bay4/florida/L3_1D_pace_v2"        # + /OC_<AOP|BGC|IOP>
PACE_PGS = "/srv/pgs/rois2/florida/L3_1D_pace_v2"      # published copy
PACE_STATE = "/mnt/bay3/florida/state_pace_v2"
PACE_AREA_WEIGHTING = 3                                 # as MODIS OC
PACE_START = "2024-03-05"                 # PACE OCI first L2 (CMR)
OLCI_START = "2016-04-01"                 # OLCI S3A first EFR L2 (S3B from 2018-04-25)
# ---------------------------------------------------------------- OLCI (south_fl, 300 m)
# User 2026-12-22/29/30: south_fl box = the published OLCI daily means'
# extent; L2 made by our own l2gen from NASA L1 EFR (NASA's EFR L2 ends
# 2026-04-14; same atmospheric correction as NASA, same way for all dates).
# Grid: 1/384 deg (l2bin Q, l3mapgen qkm), nested 4x4 in the MODIS grid
# (box = MODIS GOM rows 456-671, cols 1416-1751).
OLCI_BOX = dict(west=-83.25, south=24.0, east=-79.75, north=26.25)
OLCI_L2_ROOT = "/srv/pgs/rois2/south_fl"                # + /L2_OLCIS3<A|B>_l2gen
OLCI_MASTER = "/mnt/bay4/south_fl/L3_1D_olci_v2"        # + /S3A, /S3B
OLCI_PGS = "/srv/pgs/rois2/south_fl/L3_1D_olci_v2"      # published copy
OLCI_STATE = "/mnt/bay3/south_fl/state_olci_v2"
OLCI_L2PROD = "aot_865 angstrom Rrs_vvv chlor_a Kd_490 nflh"   # NASA OLCI OC suite + nflh
OLCI_RRS_BANDS = (400, 412, 443, 490, 510, 560, 620, 665, 674, 681)  # visible (user 2026-12-29)
# Scene-correction target = PACE OCI clear-water nflh (PACE chlor_a < 0.2,
# south_fl), median of daily medians by calendar month, 2024-03..2026-12
# (2026-12-31; a single 0.0455 left a -0.02..-0.05 bias Jun-Dec 2026).
OLCI_FLH_TARGET = {1: 0.0488, 2: 0.0458, 3: 0.0447, 4: 0.0337, 5: 0.0562, 6: 0.0678,
                   7: 0.0661, 8: 0.0710, 9: 0.0815, 10: 0.0620, 11: 0.0548, 12: 0.0657}
OLCI_CLEAR_CHL = 0.2         # mg m-3: clear-water pixels for the scene anchor
OLCI_AREA_WEIGHTING = 1      # pixel box (3 = polygon: 27x slower at 250 m, same result; test 2026-12-31)
OLCI_MIN_CLEAR = 300         # 1 km pilot cells; scaled x16 on the 1/384 grid
# OLCI ABI: Rrs_547 estimated from Rrs_560 (OLCI has no 547 band); linear fit
# Rrs_547.4 = s * Rrs_560.1 + i on PACE OCI south_fl dailies 2024-2026 (every 6th
# day, 2.0 M pixels, all waters). ABI median -0.3% vs true 547 (user 2027-01-01).
OLCI_ABI_547_FROM_560 = (0.985, 0.00042)
NIGHTLY_PACE_NRT_DAYS = 60               # NRT window for PACE (finals lag weeks)
CLIM_VERSION = "clim_v4"                 # bump when the method changes (v3 2026-12-19: nflh/ABI NASA FLH mask; v4 2027-01-01: negative nflh excluded at L2)
                                         # v2: all-sky par, par not straylight-screened
ANOM_SIGNIFICANT_DIGITS = 3   # *_clim/*_anom layers in L3 files (size; <=0.05% rounding)
MASTER_CLIM_DIR = f"{MASTER_ROOT}/L3_CLIM_moda_v2/OC"   # local master
FAST_CLIM_DIR = f"{FAST_ROOT}/L3_CLIM_moda_v2/OC"       # SSD working copy
PGS_CLIM_DIR = f"{PGS_ROOT}/L3_CLIM_moda_v2/OC"         # published copy


CLIM_PREFIX = "GOM_MODA_OC"
DAILY_LETTER = "A"
SENSOR_NAME = "MODIS-Aqua"
DAILY_LOCK = "daily_l3.lock"
DAILY_TAG = "OC"
PRODUCT_DESC = "ocean color"
HAS_STRAY = True

# Climatology / anomaly settings per sensor (make_climatology.py and
# add_anomalies.py --sensor). VIIRS-SNPP base 2013-2025 (user 2026-12-16:
# full years only; VIIRS starts 2012-01-02).
CLIM_SENSORS = {
    "moda": dict(CLIM_PREFIX="GOM_MODA_OC", CLIM_BASE=CLIM_BASE,
                 CLIM_BANDS=CLIM_BANDS, DAILY_LETTER="A", SENSOR_NAME="MODIS-Aqua",
                 FAST_DAILY_DIR=FAST_DAILY_DIR, MASTER_DAILY_DIR=MASTER_DAILY_DIR,
                 DAILY_DIR=DAILY_DIR, FAST_CLIM_DIR=FAST_CLIM_DIR,
                 MASTER_CLIM_DIR=MASTER_CLIM_DIR, PGS_CLIM_DIR=PGS_CLIM_DIR,
                 DAILY_LOCK="daily_l3.lock", DAILY_TAG="OC",
                 PRODUCT_DESC="ocean color", HAS_STRAY=True,
                 ANOM_SIGNIFICANT_DIGITS=3),
    "vsnpp": dict(CLIM_PREFIX="GOM_VSNPP_OC", CLIM_BASE=(2013, 2025),
                  CLIM_BANDS=["chlor_a", "Kd_490", "Rrs_671", "par"],
                  DAILY_LETTER="V", SENSOR_NAME="VIIRS-SNPP",
                  FAST_DAILY_DIR=f"{FAST_ROOT}/L3_1D_snpp_v2/OC",
                  MASTER_DAILY_DIR=f"{MASTER_ROOT}/L3_1D_snpp_v2/OC",
                  DAILY_DIR=f"{PGS_ROOT}/L3_1D_snpp_v2/OC",
                  FAST_CLIM_DIR=f"{FAST_ROOT}/L3_CLIM_snpp_v2/OC",
                  MASTER_CLIM_DIR=f"{MASTER_ROOT}/L3_CLIM_snpp_v2/OC",
                  PGS_CLIM_DIR=f"{PGS_ROOT}/L3_CLIM_snpp_v2/OC",
                  DAILY_LOCK="daily_l3_vsnpp.lock", DAILY_TAG="OC",
                  PRODUCT_DESC="ocean color", HAS_STRAY=True,
                 ANOM_SIGNIFICANT_DIGITS=3),
    # Night SST (user 2026-12-16: clims + anoms for SST too). Base periods as
    # the same sensor's OC. No straylight mask; arithmetic means. Layers kept to
    # 4 significant digits (<= 0.0014 C at 28 C; OC uses 3).
    "moda_sst4": dict(CLIM_PREFIX="GOM_MODA_SST4", CLIM_BASE=CLIM_BASE,
                      CLIM_BANDS=["sst4"], DAILY_LETTER="A", SENSOR_NAME="MODIS-Aqua",
                      FAST_DAILY_DIR=SST4_FAST_DIR, MASTER_DAILY_DIR=SST4_MASTER_DIR,
                      DAILY_DIR=SST4_PGS_DIR,
                      FAST_CLIM_DIR=f"{FAST_ROOT}/L3_CLIM_moda_v2/SST4",
                      MASTER_CLIM_DIR=f"{MASTER_ROOT}/L3_CLIM_moda_v2/SST4",
                      PGS_CLIM_DIR=f"{PGS_ROOT}/L3_CLIM_moda_v2/SST4",
                      DAILY_LOCK="daily_sst4.lock", DAILY_TAG="SST4",
                      PRODUCT_DESC="night SST (4 um)", HAS_STRAY=False,
                 ANOM_SIGNIFICANT_DIGITS=4),
    "vsnpp_sstn": dict(CLIM_PREFIX="GOM_VSNPP_SSTN", CLIM_BASE=(2013, 2025),
                       CLIM_BANDS=["sst"], DAILY_LETTER="V", SENSOR_NAME="VIIRS-SNPP",
                       FAST_DAILY_DIR=f"{FAST_ROOT}/L3_1D_snpp_v2/SSTN",
                       MASTER_DAILY_DIR=f"{MASTER_ROOT}/L3_1D_snpp_v2/SSTN",
                       DAILY_DIR=f"{PGS_ROOT}/L3_1D_snpp_v2/SSTN",
                       FAST_CLIM_DIR=f"{FAST_ROOT}/L3_CLIM_snpp_v2/SSTN",
                       MASTER_CLIM_DIR=f"{MASTER_ROOT}/L3_CLIM_snpp_v2/SSTN",
                       PGS_CLIM_DIR=f"{PGS_ROOT}/L3_CLIM_snpp_v2/SSTN",
                       DAILY_LOCK="daily_sst_vsnpp.lock", DAILY_TAG="SSTN",
                       PRODUCT_DESC="night SST (11 um)", HAS_STRAY=False,
                 ANOM_SIGNIFICANT_DIGITS=4),
}


def use_clim_sensor(sensor):
    """Point the climatology/anomaly settings of this module at one sensor
    (call before creating worker processes; they inherit it by fork)."""
    globals().update(CLIM_SENSORS[sensor])


def clim_name(kind, idx):
    """kind '8D' (idx 0..45) or 'MO' (idx 0..11) -> file name."""
    y0, y1 = CLIM_BASE
    if kind == "8D":
        d0 = 8 * idx + 1
        d1 = min(d0 + 7, 366)
        return f"{CLIM_PREFIX}_CLIM_8D_D{d0:03d}-{d1:03d}_{y0}-{y1}.nc"
    return f"{CLIM_PREFIX}_CLIM_MO_M{idx + 1:02d}_{y0}-{y1}.nc"


def check_mounts():
    """Refuse to run if a disk is missing (fstab uses nofail: an unmounted
    disk is an empty dir on the root filesystem)."""
    missing = [m for m in REQUIRED_MOUNTS if not os.path.ismount(m)]
    if missing:
        raise SystemExit(f"not mounted: {', '.join(missing)} - aborting")


def pgs_ok(timeout=30):
    """True if /srv/pgs is mounted and answers within `timeout` seconds.
    Uses a subprocess so a hung CIFS mount cannot hang the caller."""
    import subprocess
    if not os.path.ismount("/srv/pgs"):
        return False
    try:
        r = subprocess.run(["stat", "-t", PGS_ROOT], capture_output=True,
                           timeout=timeout)
        return r.returncode == 0
    except subprocess.TimeoutExpired:
        return False


def safe_rmtree(path):
    """Delete only our own scratch or _v2 trees, never legacy/shared data."""
    p = os.path.realpath(path)
    ok = p.startswith(SCRATCH_ROOT + "/") or (
        "_v2" in p and (p.startswith("/srv/pgs/rois2/") or p.startswith("/mnt/bay")))
    if not ok:
        raise RuntimeError(f"refusing to delete outside scratch/_v2: {p}")
    shutil.rmtree(p, ignore_errors=True)

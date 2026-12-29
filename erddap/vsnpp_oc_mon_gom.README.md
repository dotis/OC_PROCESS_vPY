VIIRS-SNPP monthly composites of ocean color, Gulf of Mexico,
1 km, with monthly climatology and anomaly layers, from the new IMaRS Python
pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor vsnpp
--period MO`), built from the daily dataset vsnpp_oc_1d_gom.

- Windows: calendar months. ERDDAP time = composite start date (the calendar month).
- Exact start and end dates: variables `composite_start` / `composite_end`
  (one value per composite; request them with the data) and each file name,
  listed at
  https://erddap.marine.usf.edu/erddap/files/vsnpp_oc_mon_gom/
- Per pixel: mean of the window's daily values, each day counted once;
  geometric mean for chlor_a and Kd_490, arithmetic otherwise.
- Bands: chlor_a, Kd_490, Rrs_671, par (float), each with `<band>_ndays` (days used).
- Straylight: daily values in STRAYLIGHT_MASK level 2 (straylight only)
  cells excluded, except par. par is all-sky daily PAR (no cloud mask,
  as NASA's L3 PAR).
- `<band>_clim`: monthly climatological mean (base 2013-2025, per-year means
  first); `<band>_anom` = band - clim; `chlor_a_anom_log` = log10(chlor_a / chlor_a_clim).
- Files: `V<start>_<end>_GOM_OC_MO.nc` (lat, lon; no time dimension).
- Server path: `/mnt/sdd/vsnpp_oc_mon_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage ends 2026-11-02 (no VIIRS-SNPP data after that date).
- Not the same as the legacy 7-day/monthly datasets on this server.

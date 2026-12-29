VIIRS-SNPP 8-day composites of ocean color, Gulf of Mexico,
1 km, with 8-day climatology and anomaly layers, from the new IMaRS Python
pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor vsnpp
--period 8D`), built from the daily dataset vsnpp_oc_1d_gom.

- Windows: fixed day-of-year periods 1-8, 9-16, ..., 361-366 (the NASA 8-day periods; the last one has 5-6 days). ERDDAP time = composite start date (an 8-day composite covers time to time + 7 days; the last period of each
  year ends on 31 December).
- Exact start and end dates: variables `composite_start` / `composite_end`
  (one value per composite; request them with the data) and each file name,
  listed at
  https://erddap.marine.usf.edu/erddap/files/vsnpp_oc_8d_gom/
- Per pixel: mean of the window's daily values, each day counted once;
  geometric mean for chlor_a and Kd_490, arithmetic otherwise.
- Bands: chlor_a, Kd_490, Rrs_671, par (float), each with `<band>_ndays` (days used).
- Straylight: daily values in STRAYLIGHT_MASK level 2 (straylight only)
  cells excluded, except par. par is all-sky daily PAR (no cloud mask,
  as NASA's L3 PAR).
- `<band>_clim`: 8-day climatological mean (base 2013-2025, per-year means
  first); `<band>_anom` = band - clim; `chlor_a_anom_log` = log10(chlor_a / chlor_a_clim).
- Files: `V<start>_<end>_GOM_OC_8D.nc` (lat, lon; no time dimension).
- Server path: `/mnt/sdd/vsnpp_oc_8d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage ends 2026-11-02 (no VIIRS-SNPP data after that date).
- Not the same as the legacy 7-day/monthly datasets on this server.

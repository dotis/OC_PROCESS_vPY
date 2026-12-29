VIIRS-SNPP monthly composites of Night SST (11 um), Gulf of Mexico,
1 km, with monthly climatology and anomaly layers, from the new IMaRS Python
pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor vsnpp_sstn
--period MO`), built from the daily dataset vsnpp_sstn_1d_gom.

- Windows: calendar months. ERDDAP time = composite start date (the calendar month).
- Exact start and end dates: variables `composite_start` / `composite_end`
  (one value per composite; request them with the data) and each file name,
  listed at
  https://erddap.marine.usf.edu/erddap/files/vsnpp_sstn_mon_gom/
- Per pixel: mean of the window's daily values, each day counted once.
- Bands: sst (float), each with `<band>_ndays` (days used).
- `<band>_clim`: monthly climatological mean (base 2013-2025, per-year means
  first); `<band>_anom` = band - clim.
- Files: `V<start>_<end>_GOM_SSTN_MO.nc` (lat, lon; no time dimension).
- Server path: `/mnt/sdd/vsnpp_sstn_mon_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage ends 2026-11-02 (no VIIRS-SNPP data after that date).
- Not the same as the legacy 7-day/monthly datasets on this server.

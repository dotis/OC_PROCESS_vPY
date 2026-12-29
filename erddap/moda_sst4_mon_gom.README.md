MODIS-Aqua monthly composites of Night SST (4 um), Gulf of Mexico,
1 km, with monthly climatology and anomaly layers, from the new IMaRS Python
pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor moda_sst4
--period MO`), built from the daily dataset moda_sst4_1d_gom.

- Windows: calendar months. ERDDAP time = composite start date (the calendar month).
- Exact start and end dates: variables `composite_start` / `composite_end`
  (one value per composite; request them with the data) and each file name,
  listed at
  https://erddap.marine.usf.edu/erddap/files/moda_sst4_mon_gom/
- Per pixel: mean of the window's daily values, each day counted once.
- Bands: sst4 (float), each with `<band>_ndays` (days used).
- `<band>_clim`: monthly climatological mean (base 2003-2022, per-year means
  first); `<band>_anom` = band - clim.
- Files: `A<start>_<end>_GOM_SST4_MO.nc` (lat, lon; no time dimension).
- Server path: `/mnt/sdd/moda_sst4_mon_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Not the same as the legacy 7-day/monthly datasets on this server.

MODIS-Aqua 8-day composites of Night SST (4 um), Gulf of Mexico,
1 km, with 8-day climatology and anomaly layers, from the new IMaRS Python
pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor moda_sst4
--period 8D`), built from the daily dataset moda_sst4_1d_gom.

- Windows: fixed day-of-year periods 1-8, 9-16, ..., 361-366 (the NASA 8-day periods; the last one has 5-6 days). ERDDAP time = composite start date (an 8-day composite covers time to time + 7 days; the last period of each
  year ends on 31 December).
- Exact start and end dates: variables `composite_start` / `composite_end`
  (one value per composite; request them with the data) and each file name,
  listed at
  https://erddap.marine.usf.edu/erddap/files/moda_sst4_8d_gom/
- Per pixel: mean of the window's daily values, each day counted once.
- Bands: sst4 (float), each with `<band>_ndays` (days used).
- `<band>_clim`: 8-day climatological mean (base 2003-2022, per-year means
  first); `<band>_anom` = band - clim.
- Files: `A<start>_<end>_GOM_SST4_8D.nc` (lat, lon; no time dimension).
- Server path: `/mnt/sdb/moda_sst4_8d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Not the same as the legacy 7-day/monthly datasets on this server.

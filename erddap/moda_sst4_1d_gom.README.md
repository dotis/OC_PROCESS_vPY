MODIS-Aqua daily night SST (4 um, SST4) for the Gulf of Mexico, 1 km, from the
new IMaRS Python pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_daily_sst4.py`).

- Grid: 1/96 deg plate carree, 18-31N, 98-78.5W (1248 x 1872).
- Method: NASA OB.DAAC L2 SST4 (R2019.0; finals where available, else NRT),
  OCSSW l2bin night=1, qual_sst4 0-1 (best+good), LAND masked,
  area_weighting=2; l3mapgen interp=area.
- Day = UTC date of the night granules (Gulf night passes ~07-11 UTC).
- Files: `A<yyyymmdd>_GOM_SST4_1D.nc` (no time dimension; time comes from the
  file name). `sst4` stored as short (scale 0.005), served as degree_C.
- Server path: `/mnt/sdb/moda_sst4_1d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage: 2002-07-04 onward (full MODIS-Aqua record), updated nightly by
  `moda/nightly.py`.
- Anomaly layers (added 2026-12-17, `moda/make_climatology.py` and
  `moda/add_anomalies.py`, sensor moda_sst4): `sst4_clim` (8-day climatology
  for the day of year, base 2003-2022, mean of yearly means) and `sst4_anom` =
  sst4 - sst4_clim (degree_C). Stored as float, 4 significant digits.

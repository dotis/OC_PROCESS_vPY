VIIRS-SNPP daily night SST (11 um, NASA SST product) for the Gulf of Mexico,
1 km, from the new IMaRS Python pipeline (OC_PROCESS_vPY, branch moda-v2:
`moda/make_daily_sst4.py --sensor vsnpp_sstn`).

- Grid: 1/96 deg plate carree, 18-31N, 98-78.5W (1248 x 1872), the same
  grid as the MODIS SST4 and the ocean color dailies.
- Method: NASA OB.DAAC L2 SST (processing version 2016.2; finals where
  available, else NRT), OCSSW l2bin night=1, qual_sst 0-1 (best+good), LAND
  masked, area_weighting=2; l3mapgen interp=area. Same method as
  moda_sst4_1d_gom, and the same product legacy SSTN used.
- Day = UTC date of the night granules (Gulf night passes ~06-10 UTC).
- Files: `V<yyyymmdd>_GOM_SSTN_1D.nc` (no time dimension; time comes from the
  file name). `sst` stored as short (scale 0.005), served as degree_C.
- Server path: `/mnt/sdc/vsnpp_sstn_1d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage: 2012-01-02 to 2026-11-02 (NASA has no
  VIIRS-SNPP data after 2026-11-02; record closed).
- Anomaly layers (added 2026-12-17, `moda/make_climatology.py` and
  `moda/add_anomalies.py`, sensor vsnpp_sstn): `sst_clim` (8-day climatology
  for the day of year, base 2013-2025, mean of yearly means) and `sst_anom` =
  sst - sst_clim (degree_C). Stored as float, 4 significant digits.

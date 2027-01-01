MODIS-Aqua daily ocean color for the Gulf of Mexico, 1 km, with 8-day
climatology and anomaly layers, from the new IMaRS Python pipeline
(OC_PROCESS_vPY, branch moda-v2: `moda/make_daily_l3.py`,
`moda/make_climatology.py`, `moda/add_anomalies.py`).

- Grid: 1/96 deg plate carree, 18-31N, 98-78.5W (1248 x 1872).
- Method: NASA OB.DAAC L2 OC (R2022.0; finals where available, else NRT),
  OCSSW l2bin flaguse LAND,CLDICE,HIGLINT, area_weighting=3; l3mapgen
  interp=area.
  par is all-sky: its own l2bin pass without the cloud mask (flaguse
  LAND,NAVFAIL,FILTER,HIGLINT, area_weighting=2, as NASA's L3 PAR).
  nflh (and ABI, computed from nflh and Rrs_547 of the same pass): own
  l2bin pass with NASA's L3 FLH mask (flaguse ATMFAIL,LAND,HILT,HISATZEN,
  STRAYLIGHT,CLDICE,COCCOLITH,LOWLW,CHLWARN,CHLFAIL,NAVWARN,MAXAERITER,
  ATMWARN,HISOLZEN,NAVFAIL,FILTER,HIGLINT,PRODWARN,MODGLINT; since
  2026-12-19). With the 3-flag mask nflh was 11-26% above NASA's 8-day
  product; with NASA's mask it is within ~2% (r 0.96), with fewer cells.
  Negative nflh is not valid: L2 pixels with nflh < 0 are excluded before
  binning (l2bin nflh=0:100; since 2027-01-01), as in NASA's current processing.
- Bands: chlor_a, Kd_490, Rrs_667, nflh, par, ABI (Hu and Feng 2016).
  Kd_490, Rrs_667, nflh, par stored as packed shorts, served as float.
- STRAYLIGHT_MASK (IMaRS, non-standard): 0 clean, 1 mixed, 2 straylight
  only. Product bands are not straylight-masked.
- Anomaly layers: `<band>_clim` (8-day climatology for the day of year,
  base 2003-2022, straylight level 2 excluded except for par), `<band>_anom` = band - clim,
  `chlor_a_anom_log` = log10(chlor_a / chlor_a_clim).
- Files: `A<yyyymmdd>_GOM_OC_1D.nc` (no time dimension; time comes from the
  file name).
- Server path: `/mnt/sdb/moda_oc_1d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY. About 8,900 files, 270 GB.
- Coverage at creation (2026-12-16): 2002-07-04 to 2026-12-10.
- Not the same as the legacy gpt-made MODIS OC datasets on this server.

VIIRS-SNPP daily ocean color for the Gulf of Mexico, 1 km, with 8-day
climatology and anomaly layers, from the new IMaRS Python pipeline
(OC_PROCESS_vPY, branch moda-v2: `moda/make_daily_l3.py --sensor vsnpp`,
`moda/make_climatology.py --sensor vsnpp`, `moda/add_anomalies.py --sensor vsnpp`).

- Grid: 1/96 deg plate carree, 18-31N, 98-78.5W (1248 x 1872), the same
  grid as moda_oc_1d_gom.
- Method: NASA OB.DAAC L2 OC (R2022.0), OCSSW l2bin flaguse
  LAND,CLDICE,HIGLINT, area_weighting=2; l3mapgen interp=area.
  par is all-sky: its own l2bin pass without the cloud mask (flaguse
  LAND,NAVFAIL,FILTER,HIGLINT, area_weighting=2, as NASA's L3 PAR).
- Bands: chlor_a, Kd_490, Rrs_671, par (no nflh or ABI: VIIRS has no
  fluorescence band). Kd_490, Rrs_671, par stored as packed shorts, served
  as float.
- STRAYLIGHT_MASK (IMaRS, non-standard): 0 clean, 1 mixed, 2 straylight
  only. Product bands are not straylight-masked.
- Anomaly layers: `<band>_clim` (8-day climatology for the day of year,
  base 2013-2025 - full years of the SNPP record, straylight level 2
  excluded except for par), `<band>_anom` = band - clim, `chlor_a_anom_log` =
  log10(chlor_a / chlor_a_clim).
- Files: `V<yyyymmdd>_GOM_OC_1D.nc` (no time dimension; time comes from the
  file name).
- Server path: `/mnt/sdc/vsnpp_oc_1d_gom/` on seashell, filled by
  `erddap/push_seashell.sh` in OC_PROCESS_vPY.
- Coverage: 2012-01-02 to 2026-11-02. The record is closed: NASA has no
  VIIRS-SNPP data after 2026-11-02.
- Not the same as the legacy gpt-made VIIRS OC datasets on this server.

PACE OCI daily apparent visible wavelength (avw), normalized fluorescence
line height (nflh) and Algal Bloom Index (ABI), West Florida, 1 km,
from the new IMaRS Python pipeline (OC_PROCESS_vPY, branch moda-v2:
`moda/make_daily_pace.py --product aop`).

- avw: own l2bin pass, product mask.
- nflh: NASA's L3 FLH mask (19 flags), negative nflh not valid (l2gen sets it to 0 + PRODWARN, excluded by the mask).
  ABI (Hu and Feng 2016) from nflh and Rrs, same mask.
- Grid: 1/96 deg plate carree, 24-31N, 89-79.5W (672 x 912): the MODIS GOM
  grid (moda_oc_1d_gom) cut to the florida box, same cell centres.
- Method: NASA OB.DAAC PACE OCI L2 V3.2 (cut to the florida box), OCSSW
  8.2.3 l2bin flaguse LAND,CLDICE,HIGLINT, area_weighting=3, one l2bin
  pass per product; l3mapgen 1km interp=area (same scheme as MODIS).
- STRAYLIGHT_MASK (IMaRS, non-standard): 0 clean, 1 mixed, 2 straylight
  only. Product bands are not straylight-masked.
- Checked against NASA L3m DAY 4 km (8 days, 2024-06 to 2026-09): median
  ratio 0.999-1.002 for every band, r 0.96-1.00 on clean cells.
- Coverage: 2024-03-05 to present, updated nightly. No climatology or
  anomaly layers yet (planned for January 2027, base 2024-2026).
- Not the same as the legacy PACE datasets on this server
  (pace_oc_aop_1d_fl, pace_oc_bgc_1d_fl).
- Files: `P<yyyymmdd>_FLORIDA_OC_AOP_1D.nc` (no time dimension; time comes
  from the file name), shared with pace_rrs_1d_fl.
- Server path: `/mnt/sdd/pace_aop_1d_fl/` on seashell, filled by
  `erddap/push_seashell.sh`.

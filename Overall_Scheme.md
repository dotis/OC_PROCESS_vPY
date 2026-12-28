#### AI satellite processing overview
#### Moving from OpenCode to Claude w/academic license

Current Projects:
1. Dashboard processing and ERDDAP (manglillo; files and processing happen on manglillo (w/new disks) and backed up to pgs); working on MODIS OC now
2. S2_MSI for Florida's Coral Reef (imarsmini; files stored on Ext. HDD); Running C2RCC on two S2 tiles to cover FCR.
3. Seascapes comparison w/4-km 8-Day OC products (on imars_mbp2; files on Ext. HDD); stalled, need to decide what's next
4. FKWQ program comparison (imars_mbp2); stalled, need to decide what's next
5. REACH eddy analysis (imars_mbp2)

Other projects to start:
1. ECOSTRESS (manglillo; files on pgs) - waiting on Glynn for LUTs; will also need to wait for processing capacity or move to imarsmin  

### NOTES ON ABOVE PROJECTS
#### Dashboard processing
 - Full scheme for satellite imagery.
 - There is a branch of this repo ("v2") where details and code are kept.
 - This is done on manglillo.
 - Copies of data are kept on /srv/pgs


#### S2_MSI for Florida's Coral Reef
 - The goal here is to develop a WQ product for the reefs using Sentinel-2
 - This is in response to the workshop held by FWC for WQ.
 - Not a lot of data to validate with, but can use AOML, SERC FKNMS, and data from MiR stations
 - Need to ask MiR folks for chl or other data of interest near the reefs
 - Use C2RCC to process S2 files
 - Or, simply use POLYMER to correct Rrs and use that. Kd seems like a good product in terms of matches to is situ data
 - Can we tell sedimentation from algal effects on water clarity in shallow areas?

#### REACH Satellite and eddy analysis
 - Report on plume, tongue, eddies, trends was developed
 - We may want to separate out the eddy analysis.
 - What other questions should we explore?

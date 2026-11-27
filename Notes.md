### AI-based PY coding for OC Processing Notes:  
#### Using OpenCode  

#### Tasks:  
1. Update level-3 mapped files using automated OPENDAP calls using PY
 - Code created: "/Users/imars_mbp2/Documents/Default Project/download_obdaac_l3m_8day.py"
 - This code can run for subsetted or full-res files
 - (default is subsetted, set "--full" flag for full files)
 - Example call:  
   python3 download_obdaac_l3m_8day.py --full \
  --start 2024-01-01 --end 2024-01-31 \
  --products chlor_a Rrs_443 adg_443 \
  --outdir "/Users/imars_mbp2/Documents/Default Project/obdaac_full"
   
 - For now (MBON meeting), use already downloaded files.
 - In the future, updates are best carried out using this new script (faster, less input needed)

 - For full global OC-CCI downloads (on Mac Mini):
 - Use "DL_oc_cci_chl.sh"
 - Or "DL_oc_cci_rrs.sh"
 - Or "DL_oc_cci_iop.sh"

 - New Method:
 - "download_cci_rrs_V2.sh" - Downloads only needed bands (chlor_a, adg_443, Rrs at 5 vis wavelengths)
 - Extracts OC-CCI data at regions defined in Excel sheet (need to specify)
 - Can set "full" tag to get global files, but global files exceed the download limits
 - Continue to use subsetted files

#### Next:
 - Ask OpenCode to create a py routine to compare time series of each variable - DONE
 - Go one product at a time and create a plot of time series, differences
 - Ask OC for guidance; like the best way to compare outputs from different sensors
 - What is the best way to show differences between sensors in each region?
 - Tables? Plots?


#### UPDATE ON 11/27/26
1. ~/DB_files/DB_vpy now has AI-generated code to recreate the dashboard processing on manglillo
2. L2 files are in the same directories
3. L3_1D files are new; now using l2bin/l3mapgen scheme
 - We will have some missing pixels due to interpolation method (no smearing at the edge of scenes)
 - Output products are the same (mean, climatology, anomaly)
4. Now using 8D and MO means for all products
5. Straylight mask applied for all composite products (not L3_1D)
6. Should be automated with a daily diagnostic email and copy to dune (ERDDAP)
7. Have ordered an 18TB HDD for seashell(?). Should all processing move here and keep a b/u on pgs?
8. 

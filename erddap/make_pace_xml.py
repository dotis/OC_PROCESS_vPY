#!/usr/bin/env python3
"""
make_pace_xml.py - ERDDAP dataset XMLs for the PACE OCI daily L3 (florida,
moda/make_daily_pace.py), published alongside the legacy PACE datasets
(user 2026-12-28). Writes erddap/<id>.xml for:
  pace_rrs_1d_fl  Rrs, all 172 OCI bands (time, wavelength, lat, lon)  <- AOP files
  pace_aop_1d_fl  avw, nflh, ABI, STRAYLIGHT_MASK                       <- AOP files
  pace_bgc_1d_fl  chlor_a, carbon_phyto, poc, pic, STRAYLIGHT_MASK      <- BGC files
  pace_iop_1d_fl  aph_442, adg_442, bbp_442, bbp_s, STRAYLIGHT_MASK     <- IOP files
(ERDDAP needs every variable of a dataset on the same axes, so Rrs with its
wavelength axis is its own dataset; rrs and aop read the same folder.)
Files on seashell: /mnt/sdd/pace_<aop|bgc|iop>_1d_fl (erddap/push_seashell.sh).
"""
import os
from xml.sax.saxutils import escape

import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "moda"))
import config as C  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
SEASHELL = "/mnt/sdd"

COMMON = (
    "Daily PACE OCI ocean color for the West Florida Shelf and eastern Gulf of "
    "Mexico (24-31N, 89-79.5W) on the same 1/96 degree (~1 km) plate carree grid "
    "as the IMaRS MODIS-Aqua Gulf of Mexico products (this box is rows 0-671, "
    "columns 864-1775 of the MODIS grid; identical cell centres). NASA OB.DAAC "
    "PACE OCI Level-2 V3.2 granules (final processing where available, else "
    "near-real-time), cut to the box, are binned with OCSSW l2bin (flaguse "
    + C.FLAGUSE + ", area_weighting=3; one l2bin pass per product) and mapped "
    "with l3mapgen (interp=area), with the same masking scheme as the MODIS "
    "products. Product bands keep straylight-affected data; STRAYLIGHT_MASK "
    "(IMaRS, non-standard) marks cells: 0 clean, 1 mixed, 2 straylight only. "
    "Checked against NASA's PACE L3m daily 4 km files (8 days, 2024-2026): "
    "median ratio 0.999-1.002 for every band. 2024-03-05 onward.")

FLH = ("nflh and ABI (Algal Bloom Index, Hu and Feng 2016, from nflh and Rrs at "
       "547 nm of the same pass) are binned in their own pass with NASA's L3 FLH "
       "mask (flaguse " + C.FLH_FLAGUSE + "); negative nflh values are valid data.")

DS = {
    "pace_rrs_1d_fl": dict(
        dir="AOP", suite="AOP",
        title="PACE OCI Daily Remote Sensing Reflectance (172 bands), West Florida, 1 km",
        summary=COMMON + " Rrs: all 172 OCI hyperspectral bands, 346-719 nm (wavelength axis).",
        keywords="Rrs, remote sensing reflectance, hyperspectral",
        vars=[("Rrs", "short", "Optical Properties", 0, 0.02, "Rainbow", "Linear")],
        wavelength=True,
        # Open Make A Graph / Data Access on a full spectrum at one pixel (user 2026-12-29).
        # Fixed clear-sky day and point: at any single pixel the latest day is often cloudy.
        defaults=dict(
            defaultDataQuery="Rrs[(2026-12-10T00:00:00Z)][][(26.0)][(-83.0)]",
            defaultGraphQuery="Rrs[(2026-12-10T00:00:00Z)][][(26.0)][(-83.0)]"
                              "&.draw=linesAndMarkers&.vars=wavelength|Rrs|&.marker=5|3")),
    "pace_aop_1d_fl": dict(
        dir="AOP", suite="AOP",
        title="PACE OCI Daily AVW, nFLH and ABI, West Florida, 1 km",
        summary=COMMON + " avw: apparent visible wavelength. " + FLH,
        keywords="avw, apparent visible wavelength, fluorescence, nflh, ABI",
        vars=[("avw", "float", "Optical Properties", 400, 700, "Rainbow", "Linear"),
              ("nflh", "short", "Ocean Color", 0, 0.5, "Rainbow", "Linear"),
              ("ABI", "float", "Ocean Color", -0.05, 0.3, "Rainbow", "Linear")]),
    "pace_bgc_1d_fl": dict(
        dir="BGC", suite="BGC",
        title="PACE OCI Daily Chlorophyll, Phytoplankton Carbon, POC and PIC, West Florida, 1 km",
        summary=COMMON + " Bands: chlor_a, carbon_phyto (phytoplankton carbon), poc, pic.",
        keywords="chlorophyll, chlor_a, phytoplankton carbon, POC, PIC",
        vars=[("chlor_a", "float", "Ocean Color", 0.01, 20, "Rainbow", "Log"),
              ("carbon_phyto", "float", "Ocean Color", 1, 1000, "Rainbow", "Log"),
              ("poc", "short", "Ocean Color", 10, 1000, "Rainbow", "Log"),
              ("pic", "short", "Ocean Color", 1e-5, 0.01, "Rainbow", "Log")]),
    "pace_iop_1d_fl": dict(
        dir="IOP", suite="IOP",
        title="PACE OCI Daily Inherent Optical Properties at 442 nm, West Florida, 1 km",
        summary=COMMON + (" Bands (OCI band 442 nm): aph_442 (phytoplankton absorption), "
                          "adg_442 (detritus + CDOM absorption), bbp_442 (particulate "
                          "backscattering), bbp_s (bbp spectral slope)."),
        keywords="IOP, absorption, aph, adg, CDOM, backscattering, bbp",
        vars=[("aph_442", "short", "Optical Properties", 0.001, 1, "Rainbow", "Log"),
              ("adg_442", "short", "Optical Properties", 0.001, 1, "Rainbow", "Log"),
              ("bbp_442", "short", "Optical Properties", 0.0001, 0.1, "Rainbow", "Log"),
              ("bbp_s", "float", "Optical Properties", 0, 3, "Rainbow", "Linear")]),
}
NULL_ATTS = ["date", "date_created", "time_coverage_start", "time_coverage_end",
             "input_granules", "n_input_granules", "ocssw_root", "empty_bin_passes"]
LICENSE = ("The data may be used and redistributed for free but is not intended for legal "
           "use, since it may contain inaccuracies. Neither the data Contributor, ERD, NOAA, "
           "nor the United States Government, nor any of their employees or contractors, "
           "makes any warranty, express or implied, including warranties of merchantability "
           "and fitness for a particular purpose, or assumes any legal liability for the "
           "accuracy, completeness, or usefulness, of this information.")


def att(name, value, typ=None):
    t = f' type="{typ}"' if typ else ""
    return f'        <att name="{name}"{t}>{escape(str(value))}</att>\n'


def var_xml(name, dtype, cat, lo, hi, pal, scale):
    return f"""    <dataVariable>
        <sourceName>{name}</sourceName>
        <destinationName>{name}</destinationName>
        <dataType>{dtype}</dataType>
        <addAttributes>
            <att name="ioos_category">{cat}</att>
            <att name="colorBarMinimum" type="double">{lo}</att>
            <att name="colorBarMaximum" type="double">{hi}</att>
            <att name="colorBarPalette">{pal}</att>
            <att name="colorBarScale">{scale}</att>
            <att name="display_scale">null</att>
            <att name="display_min">null</att>
            <att name="display_max">null</att>
        </addAttributes>
    </dataVariable>
"""


def axis(src, dst, cat, extra=""):
    return f"""    <axisVariable>
        <sourceName>{src}</sourceName>
        <destinationName>{dst}</destinationName>
        <addAttributes>
            <att name="ioos_category">{cat}</att>
{extra}        </addAttributes>
    </axisVariable>
"""


def build(did, d):
    s = d["suite"]
    rx = rf"P(\d{{8}})_FLORIDA_OC_{s}_1D\.nc"
    out = f"""<!--
  ERDDAP dataset: {d['title']} (IMaRS new pipeline).
  Generated by erddap/make_pace_xml.py; lives in github.com/USF-IMARS/erddap-config
  as datasets/{did}/dataset.xml.
  Files:  P<yyyymmdd>_FLORIDA_OC_{s}_1D.nc, no time dimension (time from the file name).
  Copied by erddap/push_seashell.sh; produced by moda/make_daily_pace.py.
-->
<dataset type="EDDGridFromNcFiles" datasetID="{did}" active="true">
    <reloadEveryNMinutes>1440</reloadEveryNMinutes>
    <updateEveryNMillis>10000</updateEveryNMillis>
    <fileDir>{SEASHELL}/pace_{d['dir'].lower()}_1d_fl/</fileDir>
    <fileNameRegex>P\\d{{8}}_FLORIDA_OC_{s}_1D\\.nc</fileNameRegex>
    <recursive>false</recursive>
    <pathRegex>.*</pathRegex>
    <metadataFrom>last</metadataFrom>
    <matchAxisNDigits>20</matchAxisNDigits>
    <fileTableInMemory>false</fileTableInMemory>
    <addAttributes>
"""
    for k, v in [("cdm_data_type", "Grid"), ("Conventions", "CF-1.10, COARDS, ACDD-1.3"),
                 ("title", d["title"]), ("summary", d["summary"]),
                 ("keywords", "Earth Science > Oceans > Ocean Optics > Ocean Color, PACE, OCI, "
                  + d["keywords"] + ", West Florida Shelf, Gulf of Mexico, IMaRS, USF"),
                 ("keywords_vocabulary", "GCMD Science Keywords"),
                 ("institution", "USF IMaRS"),
                 ("creator_name", "USF Institute for Marine Remote Sensing (IMaRS)"),
                 ("creator_type", "institution"), ("creator_url", "https://imars.marine.usf.edu"),
                 ("infoUrl", "https://imars.marine.usf.edu"), ("publisher_name", "USF IMaRS"),
                 ("publisher_type", "institution"), ("publisher_url", "https://imars.marine.usf.edu"),
                 ("acknowledgement", "PACE OCI Level-2 data: NASA Ocean Biology Distributed Active Archive Center (OB.DAAC)."),
                 ("source", f"satellite observation: PACE, OCI; NASA OB.DAAC L2 OC_{s} V3.2"),
                 ("platform", "PACE"), ("instrument", "OCI"), ("processing_level", "L3 mapped"),
                 ("license", LICENSE), ("standard_name_vocabulary", "CF Standard Name Table v70")]:
        out += att(k, v)
    out += att("geospatial_lat_resolution", "0.010416667", "double")
    out += att("geospatial_lon_resolution", "0.010416667", "double")
    for k, v in d.get("defaults", {}).items():
        out += att(k, v)
    for k in NULL_ATTS:
        out += att(k, "null")
    out += "    </addAttributes>\n"
    out += axis(f"***fileName,timeFormat=yyyyMMdd,{rx},1", "time", "Time",
                '            <att name="long_name">Time (UTC date)</att>\n'
                '            <att name="standard_name">time</att>\n'
                '            <att name="units">seconds since 1970-01-01T00:00:00Z</att>\n')
    if d.get("wavelength"):
        out += axis("wavelength", "wavelength", "Optical Properties",
                    '            <att name="units">nm</att>\n')
    nul = ('            <att name="valid_min">null</att>\n'
           '            <att name="valid_max">null</att>\n')
    out += axis("lat", "latitude", "Location", nul)
    out += axis("lon", "longitude", "Location", nul)
    for v in d["vars"]:
        out += var_xml(*v)
    if not d.get("wavelength"):
        out += """    <dataVariable>
        <sourceName>STRAYLIGHT_MASK</sourceName>
        <destinationName>STRAYLIGHT_MASK</destinationName>
        <dataType>byte</dataType>
        <addAttributes>
            <att name="ioos_category">Quality</att>
            <att name="colorBarMinimum" type="double">0</att>
            <att name="colorBarMaximum" type="double">2</att>
            <att name="colorBarNSections" type="int">3</att>
            <att name="colorBarPalette">OceanDepth</att>
        </addAttributes>
    </dataVariable>
"""
    return out + "</dataset>\n"


if __name__ == "__main__":
    for did, d in DS.items():
        p = f"{HERE}/{did}.xml"
        open(p, "w").write(build(did, d))
        print(p)

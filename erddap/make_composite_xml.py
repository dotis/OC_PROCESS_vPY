#!/usr/bin/env python3
"""
make_composite_xml.py - Write the ERDDAP dataset XMLs for the 8-day and
monthly composites (moda/make_composite.py) from the daily dataset XMLs.

For each daily XML (erddap/<sensor>_1d_gom.xml) and period (8d, mon):
  * datasetID <sensor>_<8d|mon>_gom, fileDir per DISK below, file regex
    and time axis for <L><start>_<end>_GOM_<TAG>_<8D|MO>.nc. ERDDAP time =
    the window START date (from the file name).
  * title/summary for the composite; per-file attributes nulled.
  * STRAYLIGHT_MASK dropped (not in composites); product bands are float
    (composite means); <b>_ndays (days used) added after each band.
  * colour bars, clim/anom layers as in the daily XML.
Run after changing a daily XML; output erddap/<id>.xml and <id>.README.md.

Usage: python3 erddap/make_composite_xml.py
"""
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))

# daily XML stem -> (file letter, file tag, sensor name, product, bands, base,
#                    end note)
SETS = {
    "moda_oc": ("A", "OC", "MODIS-Aqua", "Ocean Color",
                ["chlor_a", "Kd_490", "Rrs_667", "nflh", "par", "ABI"], "2003-2022", ""),
    "vsnpp_oc": ("V", "OC", "VIIRS-SNPP", "Ocean Color",
                 ["chlor_a", "Kd_490", "Rrs_671", "par"], "2013-2025",
                 " The VIIRS-SNPP record ends 2026-11-02 (no NASA L2 after that date)."),
    "moda_sst4": ("A", "SST4", "MODIS-Aqua", "Night SST (4 um)", ["sst4"], "2003-2022", ""),
    "vsnpp_sstn": ("V", "SSTN", "VIIRS-SNPP", "Night SST (11 um)", ["sst"], "2013-2025",
                   " The VIIRS-SNPP record ends 2026-11-02 (no NASA L2 after that date)."),
}
# seashell disk per dataset (user 2026-12-16: MODIS 8-day sets on sdb, where
# they replace the legacy *_7d_* sets; other composites on sdd)
DISK = {"moda_oc_8d_gom": "sdb", "moda_sst4_8d_gom": "sdb"}
# what each time step covers (user 2026-12-29: state the composite dates)
TIME_COMMENT = {
    "8d": ("Start date of the composite period. 8-day periods are the fixed NASA "
           "periods starting on day of year 1, 9, 17, ..., 361; each covers time to "
           "time + 7 days, except the last period of each year, which runs from day "
           "of year 361 to 31 December (5 days; 6 in leap years). Example: 2026-12-19 = "
           "2026-12-19 to 2026-12-26; 2026-12-27 = 2026-12-27 to 2026-12-31. The exact "
           "start and end dates of every composite are in the variables composite_start "
           "and composite_end, and in its file name, "
           "{L}<start>_<end>_GOM_{tag}_8D.nc, listed at /erddap/files/{did}/."),
    "mon": ("Start date of the composite period: the first day of the calendar month; "
            "the composite covers the whole month (e.g. 2026-11-01 = 2026-11-01 to "
            "2026-11-30). The exact start and end dates of every composite are in the "
            "variables composite_start and composite_end, and in its file name, "
            "{L}<start>_<end>_GOM_{tag}_MO.nc, listed at /erddap/files/{did}/."),
}
RESOLUTION = {"8d": "P8D", "mon": "P1M"}
PERIODS = {"8d": ("8D", "8-Day", "8-day",
                  "fixed day-of-year periods 1-8, 9-16, ..., 361-366 (the NASA 8-day "
                  "periods; the last one has 5-6 days)", "8-day"),
           "mon": ("MO", "Monthly", "monthly", "calendar months", "monthly")}
# ("source" is not nulled: the daily XML already overrides it)
NULL_ATTS = ["date_created", "time_coverage_start", "time_coverage_end", "input_files",
             "n_daily_files", "n_days_in_window", "anomaly_climatology",
             "anomaly_climatology_created", "anomaly_climatology_bin",
             "anomaly_date_added", "composite_period"]


def summary(stem, per, daily_id):
    L, tag, sensor, prod, bands, base, end = SETS[stem]
    code, Per, per_l, windows, clim = PERIODS[per]
    oc = tag == "OC"
    geo = [b for b in bands if b in ("chlor_a", "Kd_490")]
    s = (f"{Per} composites of {sensor} {prod.lower() if oc else prod} for the Gulf of "
         f"Mexico (18-31N, 98-78.5W), 1/96 degree (~1 km) plate carree grid, built from "
         f"the daily dataset {daily_id}. Windows: {windows}. Each time step is one "
         f"composite and time is its start date: "
         + ("an 8-day composite covers time to time + 7 days (the last period of each "
            "year ends on 31 December); " if per == "8d" else
            "a monthly composite covers the calendar month; ")
         + f"the exact start and end dates are the variables composite_start and "
         f"composite_end (request them with the data) and are in each file name "
         f"({L}&lt;start&gt;_&lt;end&gt;_GOM_{tag}_{code}.nc, listed at /erddap/files/{did_of(stem, per)}/). Per pixel: the mean of "
         f"the window's daily values, each day counted once"
         + (f" (geometric mean for {' and '.join(geo)}, arithmetic for the others)" if geo else "")
         + f". &lt;band&gt;_ndays = number of daily values used.")
    if oc:
        s += (" Daily values in STRAYLIGHT_MASK level 2 (straylight only) cells are "
              "excluded, except for par (not affected by straylight). par is all-sky daily "
              "PAR (binned without the cloud mask, as NASA's L3 PAR).")
        if "nflh" in bands:
            s += (" nflh and ABI come from a daily pass with NASA's L3 FLH mask (see the "
                  "daily dataset); negative nflh is not valid (excluded at Level-2 before binning).")
    s += (f" Each composite carries the matching {clim} climatological mean (base {base}, "
          f"per-year means first) as &lt;band&gt;_clim and the anomaly &lt;band&gt;_anom = "
          f"band - clim" + ("; chlor_a_anom_log = log10(chlor_a/chlor_a_clim)." if oc else ".")
          + end)
    return s


def did_of(stem, per):
    return f"{stem}_{per}_gom"


PERIOD_VARS = """    <dataVariable>
        <sourceName>composite_start</sourceName>
        <destinationName>composite_start</destinationName>
        <dataType>double</dataType>
        <addAttributes>
            <att name="ioos_category">Time</att>
            <att name="long_name">Composite period start (UTC)</att>
            <att name="units">seconds since 1970-01-01T00:00:00Z</att>
            <att name="comment">First moment covered by the composite (same value in every cell). Request it with the data to get each composite's exact dates.</att>
        </addAttributes>
    </dataVariable>
    <dataVariable>
        <sourceName>composite_end</sourceName>
        <destinationName>composite_end</destinationName>
        <dataType>double</dataType>
        <addAttributes>
            <att name="ioos_category">Time</att>
            <att name="long_name">Composite period end (UTC)</att>
            <att name="units">seconds since 1970-01-01T00:00:00Z</att>
            <att name="comment">Last moment covered by the composite (same value in every cell). ERDDAP's time and time_coverage_* give only the start date.</att>
        </addAttributes>
    </dataVariable>
"""


def ndays_block(b):
    return f"""    <dataVariable>
        <sourceName>{b}_ndays</sourceName>
        <destinationName>{b}_ndays</destinationName>
        <dataType>byte</dataType>
        <addAttributes>
            <att name="ioos_category">Statistics</att>
            <att name="colorBarMinimum" type="double">0</att>
            <att name="colorBarMaximum" type="double">31</att>
            <att name="colorBarPalette">WhiteBlack</att>
        </addAttributes>
    </dataVariable>
"""


def make(stem, per):
    L, tag, sensor, prod, bands, base, end = SETS[stem]
    code, Per, per_l, windows, clim = PERIODS[per]
    daily_id = f"{stem}_1d_gom"
    did = f"{stem}_{per}_gom"
    x = open(f"{HERE}/{daily_id}.xml").read()
    x = x[x.index("<dataset"):]                       # header comment rewritten below
    x = x.replace(f'datasetID="{daily_id}"', f'datasetID="{did}"')
    x = re.sub(r"<fileDir>.*?</fileDir>",
               f"<fileDir>/mnt/{DISK.get(did, 'sdd')}/{did}/</fileDir>", x)
    x = re.sub(r"<fileNameRegex>.*?</fileNameRegex>",
               rf"<fileNameRegex>{L}\\d{{8}}_\\d{{8}}_GOM_{tag}_{code}\\.nc</fileNameRegex>", x)
    x = re.sub(r"<sourceName>\*\*\*fileName,.*?</sourceName>",
               rf"<sourceName>***fileName,timeFormat=yyyyMMdd,{L}(\\d{{8}})_\\d{{8}}_GOM_{tag}_{code}\\.nc,1</sourceName>", x)
    # time axis (the axis right after the ***fileName source), whatever the
    # daily label (OC "Time (UTC date)", SST "... of the night granules")
    x = re.sub(r'(\*\*\*fileName,.*?<att name="long_name">)[^<]*(</att>)',
               r"\1Time (composite start date, UTC)\2"
               + '\n            <att name="comment">'
               + TIME_COMMENT[per].format(L=L, tag=tag, did=did).replace("<", "&lt;").replace(">", "&gt;")
               + "</att>", x, count=1, flags=re.S)
    # file browser: the file names carry each composite's start and end dates
    x = re.sub(r"(\n(\s*)<fileTableInMemory>.*?</fileTableInMemory>)",
               r"\1\n\2<accessibleViaFiles>true</accessibleViaFiles>", x, count=1)
    x = re.sub(r'<att name="title">.*?</att>',
               f'<att name="title">{sensor} {Per} {prod} with Anomalies, Gulf of Mexico, 1 km</att>', x)
    x = re.sub(r'<att name="summary">.*?</att>',
               f'<att name="summary">{summary(stem, per, daily_id)}</att>', x, flags=re.S)
    x = re.sub(r'(<att name="keywords">.*?)(</att>)', rf"\1, {per_l} composite\2", x)
    # per-file attributes: drop the daily list, null the composite ones
    cut = x.index("<axisVariable>")
    glob_part, rest = x[:cut], x[cut:]
    glob_part = re.sub(r'\n\s*<!-- per-file attributes.*?-->', "", glob_part)
    glob_part = re.sub(r'\n\s*<att name="[^"]+">null</att>', "", glob_part)
    nulls = "".join(f'\n        <att name="{a}">null</att>' for a in NULL_ATTS)
    nulls += f'\n        <att name="time_coverage_resolution">{RESOLUTION[per]}</att>'
    glob_part = glob_part.replace("\n    </addAttributes>", nulls + "\n    </addAttributes>", 1)
    x = glob_part + rest
    # variables
    blocks = re.findall(r"    <dataVariable>.*?</dataVariable>\n", x, flags=re.S)
    out = []
    for blk in blocks:
        name = re.search(r"<sourceName>(.*?)</sourceName>", blk).group(1)
        if name == "STRAYLIGHT_MASK":
            continue
        if name in bands:
            blk = re.sub(r"<dataType>\w+</dataType>", "<dataType>float</dataType>", blk)
            if "_QuantizeBitGroom" not in blk:
                blk = blk.replace("        </addAttributes>",
                                  '            <att name="_QuantizeBitGroomNumberOfSignificantDigits">null</att>\n'
                                  "        </addAttributes>")
            out.append(blk + ndays_block(name))
        else:
            out.append(blk)
    first = x.index("    <dataVariable>")
    last = x.rindex("</dataVariable>\n") + len("</dataVariable>\n")
    x = x[:first] + "".join(out) + PERIOD_VARS + x[last:]       # user 2026-12-29
    head = (f"<!--\n  ERDDAP dataset: {sensor} {per_l} composites, {prod}, Gulf of Mexico, 1 km\n"
            f"  (new pipeline), with {clim} climatology and anomaly layers.\n"
            f"  Generated by erddap/make_composite_xml.py from {daily_id}.xml (edit that\n"
            f"  or the generator, not this file).\n"
            f"  Lives in github.com/USF-IMARS/erddap-config as datasets/{did}/dataset.xml.\n\n"
            f"  Files:  {L}<start>_<end>_GOM_{tag}_{code}.nc (lat, lon), no time dimension;\n"
            f"          ERDDAP time = window start date from the file name.\n"
            f"  Produced by: moda/make_composite.py (sensor {stem.replace('_oc', '') if tag == 'OC' else stem},"
            f" period {code}).\n"
            f"  Copied by:  erddap/push_seashell.sh.\n-->\n")
    with open(f"{HERE}/{did}.xml", "w") as f:
        f.write(head + x)
    write_readme(stem, per, did, daily_id)
    return did


def write_readme(stem, per, did, daily_id):
    L, tag, sensor, prod, bands, base, end = SETS[stem]
    code, Per, per_l, windows, clim = PERIODS[per]
    sen = stem.replace("_oc", "") if tag == "OC" else stem
    geo = [b for b in bands if b in ("chlor_a", "Kd_490")]
    lines = [
        f"{sensor} {per_l} composites of {prod.lower() if tag == 'OC' else prod}, Gulf of Mexico,",
        f"1 km, with {clim} climatology and anomaly layers, from the new IMaRS Python",
        f"pipeline (OC_PROCESS_vPY, branch moda-v2: `moda/make_composite.py --sensor {sen}",
        f"--period {code}`), built from the daily dataset {daily_id}.",
        "",
        f"- Windows: {windows}. ERDDAP time = composite start date"
        + (" (an 8-day composite covers time to time + 7 days; the last period of each\n"
           "  year ends on 31 December)." if per == "8d" else " (the calendar month)."),
        f"- Exact start and end dates: variables `composite_start` / `composite_end`",
        f"  (one value per composite; request them with the data) and each file name,",
        f"  listed at",
        f"  https://erddap.marine.usf.edu/erddap/files/{did}/",
        "- Per pixel: mean of the window's daily values, each day counted once"
        + (f";\n  geometric mean for {' and '.join(geo)}, arithmetic otherwise." if geo else "."),
        f"- Bands: {', '.join(bands)} (float), each with `<band>_ndays` (days used).",
    ]
    if tag == "OC":
        lines += ["- Straylight: daily values in STRAYLIGHT_MASK level 2 (straylight only)",
                  "  cells excluded, except par. par is all-sky daily PAR (no cloud mask,",
                  "  as NASA's L3 PAR)."]
    lines += [f"- `<band>_clim`: {clim} climatological mean (base {base}, per-year means",
              f"  first); `<band>_anom` = band - clim"
              + ("; `chlor_a_anom_log` = log10(chlor_a / chlor_a_clim)." if tag == "OC" else "."),
              f"- Files: `{L}<start>_<end>_GOM_{tag}_{code}.nc` (lat, lon; no time dimension).",
              f"- Server path: `/mnt/{DISK.get(did, 'sdd')}/{did}/` on seashell, filled by",
              "  `erddap/push_seashell.sh` in OC_PROCESS_vPY."]
    if end:
        lines.append("- Coverage ends 2026-11-02 (no VIIRS-SNPP data after that date).")
    lines.append("- Not the same as the legacy 7-day/monthly datasets on this server.")
    with open(f"{HERE}/{did}.README.md", "w") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    for stem in SETS:
        for per in PERIODS:
            print(make(stem, per))

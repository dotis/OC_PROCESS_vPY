#!/usr/bin/env python3
"""
compare_l3.py - Compare a gpt (SNAP Mosaic) daily L3 file with an OCSSW
l2bin+l3mapgen daily L3 file produced from the same L2 inputs.

For each common product: grid shape/extent, valid fraction, distribution
stats, and point-sampled pairing statistics (correlation, bias, RMSE) using
nearest-neighbour lookup by lat/lon. Optionally writes a PNG side-by-side.

Usage:
  python3 scripts/compare_l3.py --gpt work/compare_20250605/gpt/xxx.nc \
      --ocssw work/compare_20250605/l2bin/xxx.nc \
      [--png work/compare_20250605/compare.png]
"""
import argparse
import numpy as np
import h5py


def read_dataset(path):
    """Return dict of {product: 2D array}, plus lat/lon coordinate vectors.

    Handles both OBPG-style netCDF4 (lat/lon in navigation data or as
    'lat'/'lon' variables, data possibly inside 'geophysical_data') and
    SNAP NetCDF4-CF output.
    """
    data = {}
    f = h5py.File(path, "r")

    def collect(group, prefix=""):
        for name, obj in group.items():
            if isinstance(obj, h5py.Dataset) and obj.ndim == 2:
                a = obj[()].astype("float64")
                # apply packing (OBPG L3m stores some products as scaled ints)
                if "_FillValue" in obj.attrs:
                    a[a == np.float64(obj.attrs["_FillValue"])] = np.nan
                if "scale_factor" in obj.attrs and "add_offset" in obj.attrs:
                    sf = float(obj.attrs["scale_factor"])
                    ao = float(obj.attrs["add_offset"])
                    a = a * sf + ao
                data[prefix + name] = a
            elif isinstance(obj, h5py.Group):
                collect(obj, prefix)

    for key in ("geophysical_data", "product", "bands"):
        if key in f:
            collect(f[key])
    collect(f)  # root-level datasets (OBPG L3m and SNAP put products here)
    lat = lon = None
    for g in ("navigation_data", "product", ""):
        if g and g not in f:
            continue
        base = f[g] if g else f
        if "latitude" in base:
            lat = base["latitude"][()].astype("float64")
            lon = base["longitude"][()].astype("float64")
            break
    # 1-D coordinate vectors (OBPG L3m and SNAP put lat/lon at top level)
    if lat is None:
        for name in ("latitude", "lat"):
            if name in f:
                lat = f[name][()].astype("float64")
                break
    if lon is None:
        for name in ("longitude", "lon"):
            if name in f:
                lon = f[name][()].astype("float64")
                break
    f.close()
    return data, lat, lon


def norm(a):
    """Treat 0 and negatives as invalid for log-scale OC products; keep NaN."""
    b = np.array(a, dtype="float64")
    b[b <= 0] = np.nan
    return b


def stats(x):
    x = x[np.isfinite(x)]
    if x.size == 0:
        return dict(n=0)
    return dict(n=int(x.size), mean=float(x.mean()), median=float(np.median(x)),
                p10=float(np.percentile(x, 10)), p90=float(np.percentile(x, 90)),
                std=float(x.std()))


def pair_grids(gpt_lat, gpt_lon, o_lat, o_lon, g_vals, o_vals, step=3):
    """Nearest-neighbour pairing of the two plate-carree grids.

    gpt_lat/gpt_lon are 2-D; o_lat/o_lon may be 1-D vectors (regular grid).
    Returns (g_pairs, o_pairs) flattened arrays over common VALID pixels.
    """
    # SNAP-style files carry 2-D lat/lon on a regular plate-carree grid:
    # reduce them to 1-D coordinate vectors
    if o_lat.ndim == 2:
        o_lat = o_lat[:, 0]
        o_lon = o_lon[0, :]
    if o_lat.ndim == 1:
        o_lon_g, o_lat_g = np.meshgrid(o_lon, o_lat)
    else:
        o_lon_g, o_lat_g = o_lon, o_lat
        o_lon_1d = None
    # ensure ascending coordinate vectors for searchsorted (1-D grids only)
    if o_lat.ndim == 1 and o_lat.size > 1 and o_lat[1] < o_lat[0]:
        o_lat = o_lat[::-1]
        o_vals = o_vals[::-1, :]
    if o_lon.ndim == 1 and o_lon.size > 1 and o_lon[1] < o_lon[0]:
        o_lon = o_lon[::-1]
        o_vals = o_vals[:, ::-1]
    if gpt_lat.ndim == 1:
        gpt_lat, gpt_lon = np.meshgrid(gpt_lat, gpt_lon)
    g_lat_f = gpt_lat[::step, ::step].ravel()
    g_lon_f = gpt_lon[::step, ::step].ravel()
    g_v = g_vals[::step, ::step].ravel()
    oi = np.clip(np.searchsorted(o_lat, g_lat_f), 0, len(o_lat) - 1)
    oj = np.clip(np.searchsorted(o_lon, g_lon_f), 0, len(o_lon) - 1)
    o_v = o_vals[oi, oj]
    ok = np.isfinite(g_v) & np.isfinite(o_v)
    return g_v[ok], o_v[ok]


def sample_nearest(lat2d, lon2d, lat0, lon0):
    """Index of nearest cell (works for 2-D or 1-D coords -> build 2-D grid)."""
    if lat2d.ndim == 1:
        lon2d, lat2d = np.meshgrid(lon2d, lat2d)
    d = (lat2d - lat0) ** 2 + ((lon2d - lon0 + 180) % 360 - 180) ** 2
    i, j = np.unravel_index(np.argmin(d), d.shape)
    return i, j


# sample points across the GOM (name, lat, lon)
POINTS = [
    ("west_shelf", 25.0, -96.0),
    ("desoto_canyon", 28.2, -85.8),
    ("middle_gom", 25.5, -90.0),
    ("loop_current", 24.5, -84.5),
    ("nwest_gom", 28.0, -93.5),
    ("florida_straits", 25.5, -80.0),
    ("yucatan_straits", 22.5, -86.5),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gpt", required=True)
    ap.add_argument("--ocssw", required=True)
    ap.add_argument("--png", default=None)
    args = ap.parse_args()

    gpt_data, gpt_lat, gpt_lon = read_dataset(args.gpt)
    obp_data, obp_lat, obp_lon = read_dataset(args.ocssw)

    print("=" * 70)
    print("GRID")
    print(f"  gpt   : {gpt_lat.shape}  lat {np.nanmin(gpt_lat):.3f}..{np.nanmax(gpt_lat):.3f}"
          f"  lon {np.nanmin(gpt_lon):.3f}..{np.nanmax(gpt_lon):.3f}")
    if obp_lat.ndim >= 2:
        print(f"  ocssw : {obp_lat.shape}  lat {np.nanmin(obp_lat):.3f}..{np.nanmax(obp_lat):.3f}"
              f"  lon {np.nanmin(obp_lon):.3f}..{np.nanmax(obp_lon):.3f}")
    else:
        print(f"  ocssw : lat 1-D {obp_lat.shape}, lon 1-D {obp_lon.shape}"
              f"  lat {obp_lat.min():.3f}..{obp_lat.max():.3f}  lon {obp_lon.min():.3f}..{obp_lon.max():.3f}")

    common = sorted(set(gpt_data) & set(obp_data))
    print("\ncommon products:", common)
    print("\n" + "=" * 70)
    for prod in common:
        g = norm(gpt_data[prod])
        o = norm(obp_data[prod])
        print(f"\n--- {prod} ---")
        print(f"  gpt   valid {stats(g)['n']:>8}  mean {stats(g).get('mean', float('nan')):.4f}"
              f"  median {stats(g).get('median', float('nan')):.4f}")
        print(f"  ocssw valid {stats(o)['n']:>8}  mean {stats(o).get('mean', float('nan')):.4f}"
              f"  median {stats(o).get('median', float('nan')):.4f}")
        # gridded pairing over common valid pixels
        gp, op = pair_grids(gpt_lat, gpt_lon, obp_lat, obp_lon, g, o, step=3)
        if gp.size >= 30:
            r = np.corrcoef(gp, op)[0, 1]
            rmse = float(np.sqrt(np.mean((gp - op) ** 2)))
            print(f"  paired pixels {gp.size:>7}  corr={r:.3f}  "
                  f"bias(gpt-ocssw)={np.mean(gp - op):+.4f}  rmse={rmse:.4f}")
        else:
            print(f"  paired pixels {gp.size:>7}  (too few for stats)")

    if args.png:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        prods = [p for p in ("chlor_a", "Kd_490", "Rrs_667", "nflh")
                 if p in common]
        if not prods:
            prods = common[:4]
        fig, axes = plt.subplots(len(prods), 2, figsize=(14, 4.5 * len(prods)))
        if len(prods) == 1:
            axes = axes.reshape(1, 2)
        for i, prod in enumerate(prods):
            for j, (tag, dat, lat, lon) in enumerate(
                    (("gpt", gpt_data, gpt_lat, gpt_lon),
                     ("ocssw l2bin/l3mapgen", obp_data, obp_lat, obp_lon))):
                ax = axes[i, j]
                a = norm(dat[prod])
                if lat.ndim == 1:
                    ext = [lon.min(), lon.max(), lat.min(), lat.max()]
                    im = ax.imshow(a, origin="lower", extent=ext,
                                   vmin=np.nanpercentile(a, 2),
                                   vmax=np.nanpercentile(a, 98), aspect="auto")
                else:
                    im = ax.imshow(a, vmin=np.nanpercentile(a, 2),
                                   vmax=np.nanpercentile(a, 98))
                ax.set_title(f"{prod} [{tag}]")
                plt.colorbar(im, ax=ax, shrink=0.8)
        fig.tight_layout()
        fig.savefig(args.png, dpi=110)
        print(f"\nwrote {args.png}")


if __name__ == "__main__":
    main()

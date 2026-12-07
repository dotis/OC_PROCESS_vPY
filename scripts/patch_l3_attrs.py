#!/usr/bin/env python3
"""Patch title/product_name/id (+history paths) of existing daily L3 files."""
import glob
import os
import sys

import h5py
import numpy as np

pattern = sys.argv[1] if len(sys.argv) > 1 else \
    "/srv/pgs/rois2/gom/L3_1D_moda_v2/OC/A2025????_GOM_OC_1D.nc"

def set_str_attr(h5obj, name, value):
    """Replace a string attribute (delete first to avoid fixed-size truncation)."""
    if name in h5obj.attrs:
        del h5obj.attrs[name]
    h5obj.attrs[name] = np.bytes_(value)

for p in sorted(glob.glob(pattern)):
    base = os.path.basename(p)
    l3b = p.replace("/L3_1D_", "/L3b_1D_")
    with h5py.File(p, "a") as f:
        set_str_attr(f, "title", base)
        set_str_attr(f, "product_name", base)
        set_str_attr(f, "id", "L3//" + base)
        if "history" in f.attrs:
            h = f.attrs["history"]
            h = h.decode(errors="replace") if isinstance(h, bytes) else str(h)
            import re
            h = re.sub(r"/srv/yin/dotis/\S*?work/l3tmp/main_l3b\.nc", l3b, h)
            h = re.sub(r"/srv/yin/dotis/\S*?work/l3tmp/(main|stray)_l3m\.nc", p, h)
            set_str_attr(f, "history", h)
    print("patched", base)

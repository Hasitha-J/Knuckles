# assign_uids_first.py  (pip install geopandas pandas pyarrow)
from pathlib import Path
import numpy as np
import geopandas as gpd
import pandas as pd

DATA_DIR = Path(".")
CRS = "EPSG:5235"       # SLD99 / Sri Lanka Grid 1999
OUT_EXT = ".parquet"    # ".parquet" or ".gpkg"

LAYERS = [
    ("rivers", "R_"),
    ("canals", "C_"),
    ("major_tanks", "MAJ_"),
    ("medium_tanks", "MED_"),
    ("minor_tanks", "MIN_"),
    ("proposed_tanks", "PRO_"),
]

def load_layer(stem: str) -> gpd.GeoDataFrame:
    pq = DATA_DIR / f"{stem}.parquet"
    gp = DATA_DIR / f"{stem}.gpkg"
    if pq.exists():
        gdf = gpd.read_parquet(pq)
    elif gp.exists():
        gdf = gpd.read_file(gp)
    else:
        raise FileNotFoundError(f"Missing {stem}.parquet or {stem}.gpkg")

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    gdf = gdf[gdf.geometry.apply(lambda geom: np.all(np.isfinite(geom.bounds)))].copy()
    if gdf.crs is None:
        gdf = gdf.set_crs(CRS)
    else:
        gdf = gdf.to_crs(CRS)
    return gdf

for stem, prefix in LAYERS:
    gdf = load_layer(stem).reset_index(drop=True)

    # Preserve existing ID if present (checks UID, fid, id, ID)
    existing_col = next((c for c in ["UID", "fid", "id", "ID"] if c in gdf.columns), None)
    if existing_col:
        gdf["SRC_ID"] = gdf[existing_col].astype(str)
    else:
        gdf["SRC_ID"] = ""

    width = max(5, len(str(len(gdf))))
    gdf["UID"] = [f"{prefix}{i+1:0{width}d}" for i in range(len(gdf))]

    out_path = DATA_DIR / f"{stem}_uid{OUT_EXT}"
    if OUT_EXT == ".parquet":
        gdf.to_parquet(out_path, index=False)
    else:
        gdf.to_file(out_path, layer=f"{stem}_uid", driver="GPKG")
    print(f"{stem}: {len(gdf)} features -> {out_path} (sample: {gdf['UID'].iloc[:3].tolist()})")

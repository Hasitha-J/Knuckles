# assign_us_ds_sld99.py  (pip install geopandas pandas pyarrow shapely networkx)
from pathlib import Path
import numpy as np
import geopandas as gpd
import pandas as pd
import networkx as nx
from shapely.geometry import Point
from shapely.ops import linemerge

# ---------------- CONFIG ----------------
DATA_DIR = Path(".")          # folder containing rivers/canals/major_tanks/minor_tanks
LAYER_GPKG = None             # set e.g. "network" if reading layers from a single .gpkg
TOL = 10.0                    # snapping tolerance in metres
CRS = "EPSG:5235"             # SLD99 / Sri Lanka Grid 1999 (metres)
OUT_EXT = ".parquet"          # ".parquet" or ".gpkg"

def load_layer(stem: str) -> gpd.GeoDataFrame:
    if LAYER_GPKG is not None:
        gdf = gpd.read_file(DATA_DIR / LAYER_GPKG, layer=stem)
    else:
        parquet_path = DATA_DIR / f"{stem}.parquet"
        gpkg_path = DATA_DIR / f"{stem}.gpkg"
        if parquet_path.exists():
            gdf = gpd.read_parquet(parquet_path)
        elif gpkg_path.exists():
            gdf = gpd.read_file(gpkg_path)
        else:
            raise FileNotFoundError(f"Missing {stem}.parquet or {stem}.gpkg in {DATA_DIR}")

    gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()
    gdf = gdf[gdf.geometry.apply(lambda geom: np.all(np.isfinite(geom.bounds)))].copy()
    if gdf.crs is None:
        gdf = gdf.set_crs(CRS)
    else:
        gdf = gdf.to_crs(CRS)
    return gdf

def ensure_uid(gdf: gpd.GeoDataFrame, prefix: str) -> gpd.GeoDataFrame:
    gdf = gdf.copy()
    if "UID" not in gdf.columns:
        gdf["UID"] = [f"{prefix}{i}" for i in range(len(gdf))]
    else:
        s = gdf["UID"].astype(str).str.strip()
        bad = gdf["UID"].isna() | s.isin(["", "None", "nan", "<NA>"])
        if bad.any():
            gdf.loc[bad, "UID"] = [f"{prefix}ROW{i}" for i in gdf.index[bad]]
    assert gdf["UID"].is_unique, f"Duplicate UIDs found in {prefix}!"
    return gdf

def to_single_lines(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    rows = []
    for _, row in gdf.iterrows():
        g = row.geometry
        if g is None or g.is_empty:
            continue
        if g.geom_type == "MultiLineString":
            g = linemerge(g)
        if g.geom_type == "LineString":
            parts = [g]
        elif hasattr(g, "geoms"):
            parts = [p for p in g.geoms if p.geom_type == "LineString" and not p.is_empty]
        else:
            parts = []

        parent_uid = str(row["UID"])
        for k, part in enumerate(parts):
            rec = row.to_dict()
            rec["PARENT_UID"] = parent_uid
            rec["UID"] = parent_uid if len(parts) == 1 else f"{parent_uid}_p{k+1}"
            rec["geometry"] = part
            rows.append(rec)
    return gpd.GeoDataFrame(rows, crs=gdf.crs)

def explode_polygons(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    gdf = gdf.explode(index_parts=False).reset_index(drop=True)
    return gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].copy()

# ---------------- LOAD ----------------
riv = to_single_lines(ensure_uid(load_layer("rivers"), "R_"))
can = to_single_lines(ensure_uid(load_layer("canals"), "C_"))
maj = explode_polygons(ensure_uid(load_layer("major_tanks"), "MAJ_"))
med = explode_polygons(ensure_uid(load_layer("medium_tanks"), "MED_"))
mnr = explode_polygons(ensure_uid(load_layer("minor_tanks"), "MIN_"))
pro = explode_polygons(ensure_uid(load_layer("proposed_tanks"), "PRO_"))

lines = pd.concat([riv, can], ignore_index=True)
tanks = pd.concat([maj, med, mnr, pro], ignore_index=True)

assert lines["UID"].is_unique, "Duplicate UIDs across rivers and canals!"
assert tanks["UID"].is_unique, "Duplicate UIDs across major, medium, minor, and proposed tanks!"

# ---------------- ENDPOINTS & SPATIAL INDEX ----------------
uids = lines["UID"].tolist()
G = dict(zip(lines["UID"], lines.geometry))
S = {u: Point(g.coords[0])  for u, g in G.items()}
E = {u: Point(g.coords[-1]) for u, g in G.items()}
sidx = lines.sindex

edges = set()
flags = []

# ---------------- 1. LINE -> LINE ----------------
for a in uids:
    for j in sidx.query(E[a].buffer(TOL)):
        b = uids[j]
        if b == a or G[b].distance(E[a]) > TOL:
            continue
        if E[b].distance(E[a]) <= TOL and S[b].distance(E[a]) > TOL:
            flags.append((a, b, "end-end: both flow into same point"))
            continue
        edges.add((a, b, "line-line"))

    for j in sidx.query(S[a].buffer(TOL)):
        b = uids[j]
        if b == a or G[b].distance(S[a]) > TOL:
            continue
        if S[b].distance(S[a]) <= TOL and E[b].distance(S[a]) > TOL:
            flags.append((a, b, "start-start: both start at same point"))
            continue
        edges.add((b, a, "line-line"))

# ---------------- 2. LINE <-> TANK ----------------
tb = tanks[["UID", "geometry"]].copy()
tb["geometry"] = tanks.geometry.buffer(TOL)

def to_pts(d):
    return gpd.GeoDataFrame({"UID": list(d.keys())}, geometry=list(d.values()), crs=CRS)

j_in = gpd.sjoin(to_pts(E), tb, predicate="within", lsuffix="ln", rsuffix="tk")
in_end = set(zip(j_in["UID_ln"], j_in["UID_tk"]))
edges |= {(a, t, "line-tank") for a, t in in_end}

j_out = gpd.sjoin(to_pts(S), tb, predicate="within", lsuffix="ln", rsuffix="tk")
in_start = set(zip(j_out["UID_ln"], j_out["UID_tk"]))
edges |= {(t, a, "tank-line") for a, t in in_start}

j_cross = gpd.sjoin(lines[["UID", "geometry"]], tb, predicate="intersects", lsuffix="ln", rsuffix="tk")
for a, t in zip(j_cross["UID_ln"], j_cross["UID_tk"]):
    if (a, t) not in in_end and (a, t) not in in_start:
        flags.append((a, t, "line passes through tank"))

# ---------------- 3. TANK <-> TANK (optional elevation) ----------------
j_tt = gpd.sjoin(tb, tb, predicate="intersects", lsuffix="a", rsuffix="b")
has_elev = "ELEV_MED" in tanks.columns
elev = tanks.set_index("UID")["ELEV_MED"] if has_elev else None

for a, b in set(zip(j_tt["UID_a"], j_tt["UID_b"])):
    if a >= b:
        continue
    if not has_elev:
        flags.append((a, b, "tank-tank: no elevation data"))
        continue
    ea, eb = elev[a], elev[b]
    if pd.isna(ea) or pd.isna(eb) or abs(ea - eb) < 0.5:
        flags.append((a, b, "tank-tank: equal or missing elevation"))
    else:
        edges.add((a, b, "tank-tank") if ea > eb else (b, a, "tank-tank"))

# ---------------- BUILD US / DS & SAVE ----------------
edge_df = pd.DataFrame(
    sorted(edges, key=lambda e: tuple(map(str, e))),
    columns=["FROM", "TO", "TYPE"],
)
edge_df.to_csv("connectivity_edges.csv", index=False)

pd.DataFrame(flags, columns=["A", "B", "ISSUE"]).drop_duplicates().to_csv(
    "connectivity_flags.csv", index=False
)

ds = edge_df.groupby("FROM")["TO"].agg(lambda s: ",".join(sorted(set(s))))
us = edge_df.groupby("TO")["FROM"].agg(lambda s: ",".join(sorted(set(s))))
n_ds = edge_df["FROM"].value_counts()
n_us = edge_df["TO"].value_counts()

def attach_and_save(gdf, out_stem):
    out = gdf.copy()
    out["US_ID"] = out["UID"].map(us).fillna("")
    out["DS_ID"] = out["UID"].map(ds).fillna("")
    out["N_US"] = out["UID"].map(n_us).fillna(0).astype(int)
    out["N_DS"] = out["UID"].map(n_ds).fillna(0).astype(int)
    out_path = Path(f"{out_stem}_connected{OUT_EXT}")
    if OUT_EXT == ".parquet":
        out.to_parquet(out_path, index=False)
    else:
        out.to_file(out_path, layer=f"{out_stem}_connected", driver="GPKG")

attach_and_save(riv, "rivers")
attach_and_save(can, "canals")
attach_and_save(maj, "major_tanks")
attach_and_save(med, "medium_tanks")
attach_and_save(mnr, "minor_tanks")
attach_and_save(pro, "proposed_tanks")

# ---------------- SANITY CHECKS ----------------
D = nx.from_pandas_edgelist(edge_df, "FROM", "TO", create_using=nx.DiGraph)
print(f"Edges: {len(edge_df)} | Unique flags: {len(set((f[0], f[1]) for f in flags))}")
print("Is DAG (no loops):", nx.is_directed_acyclic_graph(D))
print("Weakly connected components:", nx.number_weakly_connected_components(D))

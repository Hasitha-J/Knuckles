# build_map.py
import json, re, zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
import geopandas as gpd

LAYERS = [  # (name, parquet, colour, kind)
    ("Rivers",       "data/rivers.parquet",       "#1f77b4", "line"),
    ("Canals",       "data/canals.parquet",       "#2ca02c", "line"),
    ("Major tanks",  "data/major_tanks.parquet",  "#9467bd", "poly"),
    ("Minor tanks",  "data/minor_tanks.parquet",  "#17becf", "poly"),
]

CANAL_XLSX = Path("data/canals 1.xlsx")

def _col_idx(ref: str) -> int:
    letters = re.match(r"([A-Z]+)", ref).group(1)
    idx = 0
    for ch in letters:
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1

def load_canal_excel(path: Path) -> dict:
    if not path.exists():
        return {}
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            sst = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in sst.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iterfind(".//m:t", ns)))
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))

    grid = {}
    for c in sheet.findall(".//m:sheetData/m:row/m:c", ns):
        ref = c.attrib["r"]
        m = re.match(r"([A-Z]+)(\d+)", ref)
        col = _col_idx(m.group(1))
        row = int(m.group(2))
        t = c.attrib.get("t")
        v_el = c.find("m:v", ns)
        if v_el is None:
            is_el = c.find("m:is", ns)
            val = "".join(x.text or "" for x in is_el.iterfind(".//m:t", ns)) if is_el is not None else None
        elif t == "s":
            val = shared[int(v_el.text)]
        else:
            raw = v_el.text
            try:
                f = float(raw)
                val = int(f) if f.is_integer() else f
            except (TypeError, ValueError):
                val = raw
        if isinstance(val, str):
            val = val.strip()
        if val not in (None, ""):
            grid[(row, col)] = val

    # Resolve merged cells so shared values (e.g. combined served area) propagate
    merged_note = {}
    for mc in sheet.findall(".//m:mergeCells/m:mergeCell", ns):
        a, b = mc.attrib["ref"].split(":")
        ma, mb = re.match(r"([A-Z]+)(\d+)", a), re.match(r"([A-Z]+)(\d+)", b)
        c1, r1 = _col_idx(ma.group(1)), int(ma.group(2))
        c2, r2 = _col_idx(mb.group(1)), int(mb.group(2))
        top_val = grid.get((r1, c1))
        if top_val is not None:
            peers = [str(grid.get((r, 0), "")).strip() for r in range(r1, r2 + 1) if grid.get((r, 0))]
            for r in range(r1, r2 + 1):
                for col in range(c1, c2 + 1):
                    grid[(r, col)] = top_val
                    if len(peers) > 1:
                        merged_note[(r, col)] = "Combined: " + " + ".join(peers)

    def clean(v):
        if v is None:
            return None
        s = str(v).strip()
        return None if s in ("", "-") else v

    info = {}
    max_row = max((r for r, _ in grid), default=1)
    for r in range(2, max_row + 1):
        cid = clean(grid.get((r, 0)))
        if not cid:
            continue
        cid_s = str(cid).strip()
        rec = {
            "ID": cid_s,
            "Code": clean(grid.get((r, 1))),
            "Name": clean(grid.get((r, 2))),
            "Other Names": clean(grid.get((r, 3))),
            "Start": clean(grid.get((r, 4))),
            "End": clean(grid.get((r, 5))),
            "Remarks": clean(grid.get((r, 6))),
            "Length": clean(grid.get((r, 7))),
            "Capacity cumec": clean(grid.get((r, 8))),
            "Sys Name": clean(grid.get((r, 9))),
            "Served Area (ha)": clean(grid.get((r, 10))),
            "Served Area Note": merged_note.get((r, 10)),
            "Extra": clean(grid.get((r, 11))),
        }
        info[cid_s] = {k: v for k, v in rec.items() if v is not None}
    return info

data = []
for name, path, color, kind in LAYERS:
    gdf = gpd.read_parquet(path)
    if name == "Canals":
        # Compute accurate GIS length in projected metres (EPSG:5235) before reprojecting/simplifying
        gdf_m = gdf if (gdf.crs is not None and gdf.crs.is_projected) else gdf.to_crs(5235)
        seg_len = gdf_m.geometry.length
        gdf["GIS_LEN_M"] = seg_len.round(1)
        if "ID" in gdf.columns:
            clean_id = gdf["ID"].fillna("").astype(str).str.strip()
            has_id = clean_id != ""
            totals = seg_len[has_id].groupby(clean_id[has_id]).sum().round(1)
            counts = clean_id[has_id].value_counts()
            gdf["GIS_ID_TOTAL_M"] = clean_id.map(totals).where(has_id, None)
            gdf["GIS_ID_SEGS"] = clean_id.map(counts).where(has_id, None)
    if gdf.crs is not None and gdf.crs.to_epsg() != 4326:
        gdf = gdf.to_crs(4326)
    gdf["geometry"] = gdf.geometry.simplify(0.00003)   # ~3 m, keeps the file small
    data.append({"name": name, "color": color, "kind": kind,
                 "fc": json.loads(gdf.to_json())})

canal_info = load_canal_excel(CANAL_XLSX)
print(f"Loaded {len(canal_info)} canal metadata records from {CANAL_XLSX}")

html = open("template.html", encoding="utf-8").read()
out = (
    html.replace("__DATA__", json.dumps(data))
        .replace("__CANAL_INFO__", json.dumps(canal_info))
)
for target in ("map.html", "index.html"):
    open(target, "w", encoding="utf-8").write(out)
print("Saved map.html and index.html")
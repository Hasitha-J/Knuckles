import pandas as pd
import requests

BASE = (
    "https://services3.arcgis.com/J7ZFXmR8rSmQ3FGf/arcgis/rest/services/"
    "Scheme_Data_2/FeatureServer/10/query"
)

OUT_FIELDS = (
    "OBJECTID,Res_Name,Scheme,Tank_Code,Type,Rivr_Basin,Range,Range_Code,"
    "Division,Division_Code,BTL_m_MSL,FSL_m_MSL,HFL_m_MSL,Catch_ha,"
    "Cap_FSL_MCM,Cap_FSL_Acft,Dead_MCM,Dead_Acft,Live_MCM,Live_Acft,Shape__Area"
)

def query_arcgis(where="1=1", object_ids=None):
    params = {
        "f": "json",
        "where": where,
        "outFields": OUT_FIELDS,
        "returnGeometry": "false",
        "resultRecordCount": 2000,
    }
    if object_ids:
        params["objectIds"] = ",".join(map(str, object_ids))
    r = requests.get(BASE, params=params, timeout=30)
    r.raise_for_status()
    data = r.json()
    if "error" in data:
        raise RuntimeError(data["error"])
    return pd.DataFrame([f["attributes"] for f in data.get("features", [])])

# 1) Single record test (your original URL)
df_232 = query_arcgis(object_ids=[232])

# 2) Pull the full layer once, then match your `true` reservoir names locally
df_all = query_arcgis(where="1=1")
df_all.to_csv("scheme_data_layer10.csv", index=False)
print(df_232.to_string(index=False))

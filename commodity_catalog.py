# commodity_catalog.py : a LARGE catalogue of commodity prices, from three free sources.
#
#   1. Yahoo Finance        western futures (CME, ICE, COMEX, SGX...), daily           ticker "CL=F"
#   2. Chinese exchanges    SHFE, INE, DCE, ZCE, GFEX main contracts, daily, in CNY     ticker "CN:RU0"
#      (via Sina Finance)   rubber, PET, industrial silicon, plastics, chemicals...
#   3. World Bank           "Pink Sheet": ~70 monthly SPOT prices since 1960, in USD    ticker "WB:Rubber, RSS3"
#      (monthly, free)      rubber, fertilizers, timber, tea, palm oil, coal, LNG...
#   4. EIA (needs the key)  daily SPOT prices: WTI, Brent, Henry Hub, gasoline...      ticker "EIA:RWTC"
#
# A ticker with a prefix (CN: or WB:) is understood by data.load_closes(), which fetches it from the right place.

import io
import json
import re

import pandas as pd
import requests
import streamlit as st

HEADERS = {"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn"}
SINA_URL = "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/InnerFuturesNewService.getDailyKLine"

# The groups shown in the "Browse by group" menu, in this order ("Featured" is added by the page).
GROUPS = [
    "Energy",
    "Precious metals",
    "Base metals & minerals",
    "Rubber, plastics & chemicals",
    "Grains & oilseeds",
    "Softs & livestock",
    "Fertilizers",
    "Wood, paper & freight",
]

# ---------------------------------------------------------------------------
# 1) CHINESE FUTURES. Format: symbol -> (name, exchange, group, price unit, note)
#    Prices are in yuan (CNY) per tonne unless the unit says otherwise.
# ---------------------------------------------------------------------------
CHINA: dict[str, tuple[str, str, str, str, str]] = {
    # --- rubber, plastics, chemicals ---
    "RU0": ("Natural rubber", "SHFE", "Rubber, plastics & chemicals", "/t", "Natural rubber, the benchmark for tyres."),
    "NR0": ("20# rubber (TSR20)", "INE", "Rubber, plastics & chemicals", "/t", "Technically specified rubber, open to foreign traders."),
    "BR0": ("Butadiene (synthetic) rubber", "SHFE", "Rubber, plastics & chemicals", "/t", "Synthetic rubber BR."),
    "PR0": ("PET bottle chip", "ZCE", "Rubber, plastics & chemicals", "/t", "Bottle-grade PET resin: the plastic of drink bottles."),
    "TA0": ("PTA (purified terephthalic acid)", "ZCE", "Rubber, plastics & chemicals", "/t", "Polyester raw material, upstream of PET."),
    "EG0": ("Ethylene glycol (MEG)", "DCE", "Rubber, plastics & chemicals", "/t", "Polyester raw material, upstream of PET."),
    "PX0": ("Paraxylene", "ZCE", "Rubber, plastics & chemicals", "/t", "Raw material of PTA, polyester and PET."),
    "PF0": ("Polyester short fibre", "ZCE", "Rubber, plastics & chemicals", "/t", "Polyester staple fibre."),
    "PP0": ("Polypropylene (PP)", "DCE", "Rubber, plastics & chemicals", "/t", "Plastic resin PP."),
    "L0": ("Polyethylene (LLDPE)", "DCE", "Rubber, plastics & chemicals", "/t", "Plastic resin LLDPE."),
    "V0": ("PVC", "DCE", "Rubber, plastics & chemicals", "/t", "Polyvinyl chloride resin."),
    "EB0": ("Styrene", "DCE", "Rubber, plastics & chemicals", "/t", "Raw material of polystyrene."),
    "PL0": ("Propylene", "DCE", "Rubber, plastics & chemicals", "/t", "Raw material of polypropylene."),
    "MA0": ("Methanol", "ZCE", "Rubber, plastics & chemicals", "/t", "Methanol, a base chemical."),
    "SH0": ("Caustic soda", "ZCE", "Rubber, plastics & chemicals", "/t", "Sodium hydroxide."),
    "SA0": ("Soda ash", "ZCE", "Rubber, plastics & chemicals", "/t", "Sodium carbonate, used in glass."),
    "FG0": ("Glass", "ZCE", "Rubber, plastics & chemicals", "/t", "Flat glass."),
    # --- base metals, steel chain, battery and solar materials ---
    "SI0": ("Industrial silicon", "GFEX", "Base metals & minerals", "/t",
            "Metal silicon: the raw material of silicones (organosilicon), aluminium alloys and polysilicon."),
    "PS0": ("Polysilicon", "GFEX", "Base metals & minerals", "/t", "Solar-grade polysilicon."),
    "LC0": ("Lithium carbonate", "GFEX", "Base metals & minerals", "/t", "Battery-grade lithium carbonate."),
    "AL0": ("Aluminium (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Aluminium, SHFE."),
    "AO0": ("Alumina", "SHFE", "Base metals & minerals", "/t", "Alumina, the intermediate between bauxite and aluminium."),
    "AD0": ("Cast aluminium alloy", "SHFE", "Base metals & minerals", "/t", "Recycled aluminium alloy."),
    "CU0": ("Copper (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Copper, SHFE."),
    "BC0": ("Copper, bonded (INE)", "INE", "Base metals & minerals", "/t", "International copper, bonded warehouse."),
    "ZN0": ("Zinc (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Zinc, SHFE."),
    "NI0": ("Nickel (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Nickel, SHFE."),
    "SN0": ("Tin (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Tin, SHFE."),
    "PB0": ("Lead (Shanghai)", "SHFE", "Base metals & minerals", "/t", "Lead, SHFE."),
    "SS0": ("Stainless steel", "SHFE", "Base metals & minerals", "/t", "Stainless steel."),
    "RB0": ("Steel rebar", "SHFE", "Base metals & minerals", "/t", "Construction steel."),
    "HC0": ("Hot-rolled coil", "SHFE", "Base metals & minerals", "/t", "Flat steel."),
    "I0": ("Iron ore (Dalian)", "DCE", "Base metals & minerals", "/t", "Iron ore, 62% fines benchmark in China."),
    "SM0": ("Manganese silicon", "ZCE", "Base metals & minerals", "/t", "Steel alloy."),
    "SF0": ("Ferrosilicon", "ZCE", "Base metals & minerals", "/t", "Steel alloy."),
    "J0": ("Coke", "DCE", "Energy", "/t", "Metallurgical coke."),
    "JM0": ("Coking coal", "DCE", "Energy", "/t", "Coking coal."),
    # --- energy ---
    "SC0": ("Crude oil (Shanghai INE)", "INE", "Energy", "/bbl", "Chinese crude oil benchmark, in yuan per barrel."),
    "FU0": ("Fuel oil", "SHFE", "Energy", "/t", "High-sulphur fuel oil."),
    "LU0": ("Low-sulphur fuel oil", "INE", "Energy", "/t", "Marine fuel LSFO."),
    "PG0": ("LPG", "DCE", "Energy", "/t", "Liquefied petroleum gas."),
    "BU0": ("Bitumen", "SHFE", "Energy", "/t", "Asphalt for roads."),
    # --- precious metals ---
    "AU0": ("Gold (Shanghai)", "SHFE", "Precious metals", "/g", "Gold, in yuan per gram."),
    "AG0": ("Silver (Shanghai)", "SHFE", "Precious metals", "/kg", "Silver, in yuan per kilogram."),
    # --- grains, oilseeds ---
    "C0": ("Corn (Dalian)", "DCE", "Grains & oilseeds", "/t", "Corn."),
    "A0": ("Soybean No.1", "DCE", "Grains & oilseeds", "/t", "Non-GMO soybeans."),
    "B0": ("Soybean No.2", "DCE", "Grains & oilseeds", "/t", "Imported soybeans."),
    "M0": ("Soybean meal (Dalian)", "DCE", "Grains & oilseeds", "/t", "Soybean meal."),
    "Y0": ("Soybean oil (Dalian)", "DCE", "Grains & oilseeds", "/t", "Soybean oil."),
    "P0": ("Palm oil (Dalian)", "DCE", "Grains & oilseeds", "/t", "Palm oil."),
    "OI0": ("Rapeseed oil", "ZCE", "Grains & oilseeds", "/t", "Rapeseed (canola) oil."),
    "RM0": ("Rapeseed meal", "ZCE", "Grains & oilseeds", "/t", "Rapeseed meal."),
    "RS0": ("Rapeseed", "ZCE", "Grains & oilseeds", "/t", "Rapeseed."),
    # --- softs, livestock ---
    "SR0": ("Sugar (Zhengzhou)", "ZCE", "Softs & livestock", "/t", "White sugar."),
    "CF0": ("Cotton (Zhengzhou)", "ZCE", "Softs & livestock", "/t", "Cotton."),
    "CY0": ("Cotton yarn", "ZCE", "Softs & livestock", "/t", "Cotton yarn."),
    "JD0": ("Eggs", "DCE", "Softs & livestock", "/500 kg", "Eggs, in yuan per 500 kg."),
    "LH0": ("Live hogs", "DCE", "Softs & livestock", "/t", "Hogs: a key driver of Chinese inflation."),
    "AP0": ("Apples", "ZCE", "Softs & livestock", "/t", "Apples."),
    "CJ0": ("Red dates (jujube)", "ZCE", "Softs & livestock", "/t", "Red dates."),
    "PK0": ("Peanuts", "ZCE", "Softs & livestock", "/t", "Peanuts."),
    # --- fertilizers ---
    "UR0": ("Urea", "ZCE", "Fertilizers", "/t", "Nitrogen fertilizer."),
    # --- wood, paper, freight ---
    "SP0": ("Pulp", "SHFE", "Wood, paper & freight", "/t", "Paper pulp."),
    "LG0": ("Logs", "DCE", "Wood, paper & freight", "/m³", "Softwood logs, in yuan per cubic metre."),
    "BB0": ("Plywood", "DCE", "Wood, paper & freight", "/sheet", "Plywood, in yuan per sheet."),
    "FB0": ("Fibreboard", "DCE", "Wood, paper & freight", "/sheet", "Fibreboard, in yuan per sheet."),
    "EC0": ("Container freight (Shanghai-Europe)", "INE", "Wood, paper & freight", " pts", "SCFIS Europe freight index: points, not money."),
}
NOT_MONEY = {"EC0"}  # index points rather than a price in yuan

# ---------------------------------------------------------------------------
# 2) YAHOO FINANCE (western futures). Format: ticker -> (name, group, unit label as quoted, major-currency factor, note)
#    Grains and many softs are quoted in US CENTS: factor 0.01 turns them into dollars when we convert.
# ---------------------------------------------------------------------------
YAHOO: dict[str, tuple[str, str, str, float, str]] = {
    "CL=F": ("WTI crude oil", "Energy", "USD/bbl", 1.0, "NYMEX front month."),
    "BZ=F": ("Brent crude oil", "Energy", "USD/bbl", 1.0, "ICE front month."),
    "NG=F": ("Natural gas (Henry Hub)", "Energy", "USD/mmbtu", 1.0, "NYMEX front month."),
    "HO=F": ("Heating oil / diesel", "Energy", "USD/gal", 1.0, "NYMEX ULSD front month."),
    "RB=F": ("Gasoline (RBOB)", "Energy", "USD/gal", 1.0, "NYMEX front month."),
    "GC=F": ("Gold", "Precious metals", "USD/oz", 1.0, "COMEX front month."),
    "SI=F": ("Silver", "Precious metals", "USD/oz", 1.0, "COMEX front month."),
    "PL=F": ("Platinum", "Precious metals", "USD/oz", 1.0, "NYMEX front month."),
    "PA=F": ("Palladium", "Precious metals", "USD/oz", 1.0, "NYMEX front month."),
    "HG=F": ("Copper (COMEX)", "Base metals & minerals", "USD/lb", 1.0, "COMEX front month."),
    "ALI=F": ("Aluminum (COMEX)", "Base metals & minerals", "USD/t", 1.0, "COMEX front month."),
    "TIO=F": ("Iron ore 62% (SGX)", "Base metals & minerals", "USD/t", 1.0, "SGX iron ore 62% Fe front month."),
    "ZW=F": ("Wheat (CBOT)", "Grains & oilseeds", "USc/bu", 0.01, "Chicago soft red winter wheat."),
    "KE=F": ("Wheat (Kansas City)", "Grains & oilseeds", "USc/bu", 0.01, "Hard red winter wheat."),
    "ZC=F": ("Corn (CBOT)", "Grains & oilseeds", "USc/bu", 0.01, "Chicago corn."),
    "ZS=F": ("Soybeans (CBOT)", "Grains & oilseeds", "USc/bu", 0.01, "Chicago soybeans."),
    "ZO=F": ("Oats", "Grains & oilseeds", "USc/bu", 0.01, "Chicago oats."),
    "ZL=F": ("Soybean oil (CBOT)", "Grains & oilseeds", "USc/lb", 0.01, "Chicago soybean oil."),
    "ZM=F": ("Soybean meal (CBOT)", "Grains & oilseeds", "USD/short ton", 1.0, "Chicago soybean meal."),
    "ZR=F": ("Rough rice", "Grains & oilseeds", "USD/cwt", 1.0, "Chicago rough rice."),
    "KC=F": ("Coffee (arabica)", "Softs & livestock", "USc/lb", 0.01, "ICE coffee C."),
    "CC=F": ("Cocoa (ICE)", "Softs & livestock", "USD/t", 1.0, "ICE US cocoa."),
    "SB=F": ("Sugar No.11", "Softs & livestock", "USc/lb", 0.01, "ICE raw sugar."),
    "CT=F": ("Cotton No.2", "Softs & livestock", "USc/lb", 0.01, "ICE cotton."),
    "OJ=F": ("Orange juice", "Softs & livestock", "USc/lb", 0.01, "ICE frozen concentrated orange juice."),
    "LE=F": ("Live cattle", "Softs & livestock", "USc/lb", 0.01, "CME live cattle."),
    "GF=F": ("Feeder cattle", "Softs & livestock", "USc/lb", 0.01, "CME feeder cattle."),
    "HE=F": ("Lean hogs", "Softs & livestock", "USc/lb", 0.01, "CME lean hogs."),
    "DC=F": ("Milk (Class III)", "Softs & livestock", "USD/cwt", 1.0, "CME Class III milk."),
    "LBR=F": ("Lumber", "Wood, paper & freight", "USD/1000 bf", 1.0, "CME lumber."),
}

# ---------------------------------------------------------------------------
# 3) WORLD BANK "PINK SHEET" (monthly). The Excel file is found by reading the World Bank page, because its address changes
#    every month.
# ---------------------------------------------------------------------------
WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_GROUP_RULES = [  # first rule that matches the series name wins
    ("Energy", r"^(Crude oil|Coal|Natural gas|Liquefied)"),
    ("Precious metals", r"^(Gold|Silver|Platinum)$"),
    ("Base metals & minerals", r"^(Aluminum|Copper|Iron ore|Lead|Nickel|Tin|Zinc)"),
    ("Fertilizers", r"^(Phosphate|DAP|TSP|Urea|Potassium)"),
    ("Rubber, plastics & chemicals", r"^Rubber"),
    ("Wood, paper & freight", r"^(Logs|Sawnwood|Plywood)"),
    ("Grains & oilseeds", r"^(Barley|Maize|Sorghum|Rice|Wheat|Soybean|Palm|Coconut|Groundnut|Rapeseed|Sunflower|Fish meal)"),
    ("Softs & livestock", r"^(Cocoa|Coffee|Tea|Sugar|Banana|Orange|Beef|Chicken|Lamb|Shrimp|Tobacco|Cotton)"),
]


@st.cache_data(ttl=86400, show_spinner="Downloading World Bank commodity prices...")
def load_wb_table() -> tuple[pd.DataFrame, dict[str, str]]:
    """All World Bank monthly prices: (table with one column per commodity, {commodity: unit}). Empty if unreachable."""
    try:
        page = requests.get(WB_PAGE, headers=HEADERS, timeout=40).text
        url = re.search(r"https://thedocs\.worldbank\.org/[^\"' ]*CMO-Historical-Data-Monthly\.xlsx", page).group(0)
        raw = pd.read_excel(io.BytesIO(requests.get(url, headers=HEADERS, timeout=90).content), sheet_name="Monthly Prices", header=None)
    except Exception:
        return pd.DataFrame(), {}
    data = raw.iloc[6:]
    data = data[data[0].astype(str).str.match(r"^\d{4}M\d{2}$")]  # rows like "2026M10"
    index = pd.to_datetime(data[0].str.replace("M", "-") + "-01")
    table, units = {}, {}
    for col in range(1, raw.shape[1]):
        name = str(raw.iloc[4, col]).replace("**", "").strip()
        series = pd.to_numeric(data[col], errors="coerce")
        series.index = index
        if name and name != "nan" and series.notna().any():
            table[name], units[name] = series.dropna(), str(raw.iloc[5, col]).strip("() ")
    return pd.DataFrame(table), units


@st.cache_data(ttl=3600, show_spinner=False)
def load_china(symbol: str) -> pd.Series:
    """Daily closing prices of the main (continuous) contract of a Chinese futures exchange."""
    resp = requests.get(SINA_URL, params={"symbol": symbol}, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    rows = json.loads(re.search(r"\((\[.*\])\)", resp.text, re.S).group(1))
    series = pd.Series(
        pd.to_numeric([r["c"] for r in rows], errors="coerce"), index=pd.to_datetime([r["d"] for r in rows]), name="Close"
    )
    return series[series > 0].dropna()


def load_wb(name: str) -> pd.Series:
    table, _ = load_wb_table()
    if name not in table:
        raise ValueError(f"World Bank series not found: {name}")
    return table[name].dropna()


def load_special(ticker: str) -> pd.Series | None:
    """Prices for a ticker that does not come from Yahoo (CN: or WB: prefix). None means 'ask Yahoo'."""
    if ticker.startswith("CN:"):
        return load_china(ticker[3:])
    if ticker.startswith("WB:"):
        return load_wb(ticker[3:])
    if ticker.startswith("EIA:"):
        return load_eia_spot(ticker[4:])
    return None


# ---------------------------------------------------------------------------
# 3b) EIA DAILY SPOT PRICES (free key, see .streamlit/secrets.toml). Format: series id -> (name, unit)
# ---------------------------------------------------------------------------
EIA_SPOT: dict[str, tuple[str, str]] = {
    "RWTC": ("WTI crude oil, Cushing OK", "/bbl"),
    "RBRTE": ("Brent crude oil, Europe", "/bbl"),
    "RNGWHHD": ("Natural gas, Henry Hub", "/mmbtu"),
    "EER_EPMRU_PF4_Y35NY_DPG": ("Gasoline (conventional), New York Harbor", "/gal"),
    "EER_EPMRU_PF4_RGC_DPG": ("Gasoline (conventional), US Gulf Coast", "/gal"),
    "EER_EPMRR_PF4_Y05LA_DPG": ("Gasoline (RBOB), Los Angeles", "/gal"),
    "EER_EPD2F_PF4_Y35NY_DPG": ("Heating oil No.2, New York Harbor", "/gal"),
    "EER_EPD2DXL0_PF4_Y35NY_DPG": ("Ultra-low sulfur diesel, New York Harbor", "/gal"),
    "EER_EPD2DXL0_PF4_RGC_DPG": ("Ultra-low sulfur diesel, US Gulf Coast", "/gal"),
    "EER_EPD2DC_PF4_Y05LA_DPG": ("CARB diesel, Los Angeles", "/gal"),
    "EER_EPJK_PF4_RGC_DPG": ("Jet fuel (kerosene-type), US Gulf Coast", "/gal"),
    "EER_EPLLPA_PF4_Y44MB_DPG": ("Propane, Mont Belvieu TX", "/gal"),
}


def eia_key() -> str | None:
    try:
        key = st.secrets["EIA_API_KEY"]  # raises if there is no secrets file or no such key
    except Exception:
        return None
    return key if key and key != "votre_cle_ici" else None


@st.cache_data(ttl=3600, show_spinner="Downloading EIA spot prices...")
def load_eia_spot(series_id: str) -> pd.Series:
    """Daily spot price history of one EIA series."""
    key = eia_key()
    if not key:
        raise ValueError("The EIA key is missing (.streamlit/secrets.toml)")
    route = "natural-gas/pri/fut" if series_id == "RNGWHHD" else "petroleum/pri/spt"
    rows, offset = [], 0
    while True:  # at most 5000 rows per call
        resp = requests.get(
            f"https://api.eia.gov/v2/{route}/data/",
            params={"api_key": key, "frequency": "daily", "data[0]": "value", "facets[series][]": series_id,
                    "sort[0][column]": "period", "sort[0][direction]": "asc", "length": 5000, "offset": offset},
            timeout=90,
        )
        resp.raise_for_status()
        body = resp.json()["response"]
        rows += body["data"]
        offset += 5000
        if offset >= int(body["total"]):
            break
    series = pd.Series(pd.to_numeric([r["value"] for r in rows], errors="coerce"), index=pd.to_datetime([r["period"] for r in rows]))
    return series.dropna()


# ---------------------------------------------------------------------------
# 4) WHAT EACH PRICE MEANS: currency, unit, how often it is updated
# ---------------------------------------------------------------------------
def asset_meta(ticker: str) -> dict | None:
    """currency, scale (to the major currency), label (unit as quoted), per, money (is it a price in a currency?), freq,
    kind (spot or futures) and note (a sentence shown under the title). None = a plain Yahoo asset (stocks, FX...)."""
    if ticker.startswith("CN:"):
        info = CHINA.get(ticker[3:])
        per = info[3] if info else "/t"
        money = ticker[3:] not in NOT_MONEY
        return dict(currency="CNY", scale=1.0, label=f"CNY{per}" if money else "points", per=per if money else "", money=money,
                    freq="daily", kind="futures",
                    note="FUTURES price: main contract of a Chinese exchange (daily). It is not the spot price, and it can jump when "
                    "the main contract rolls to the next month.")
    if ticker.startswith("WB:"):
        unit = load_wb_table()[1].get(ticker[3:], "")
        note = ("SPOT price, monthly average (World Bank Pink Sheet): one point per month, and returns compare monthly averages.")
        if unit.startswith("$/"):
            return dict(currency="USD", scale=1.0, label=f"USD/{unit[2:]}", per="/" + unit[2:], money=True, freq="monthly", kind="spot", note=note)
        return dict(currency="USD", scale=1.0, label=unit, per="", money=False, freq="monthly", kind="spot", note=note)  # index, cents/sheet
    if ticker.startswith("EIA:"):
        unit = EIA_SPOT.get(ticker[4:], ("", "/bbl"))[1]
        return dict(currency="USD", scale=1.0, label=f"USD{unit}", per=unit, money=True, freq="daily", kind="spot",
                    note="SPOT price (EIA, daily, free on board). The EIA publishes it with about a week of delay.")
    if ticker in YAHOO:
        label = YAHOO[ticker][2]
        cur, per = label.split("/", 1)
        return dict(currency="USD", scale=YAHOO[ticker][3], label=label, per="/" + per, money=True, freq="daily", kind="futures",
                    note="FUTURES price: front-month contract. It is not the spot price, and it can jump when the contract rolls. "
                    "For oil and gas spot prices, see the group 'Spot prices'.")
    return None


def asset_label(ticker: str, name: str) -> str:
    """Text shown in menus: name plus where the price comes from."""
    if ticker.startswith("CN:"):
        info = CHINA.get(ticker[3:])
        return f"{name} ({info[1]}, China, daily)" if info else name
    if ticker.startswith("WB:"):
        return f"{name} (World Bank, monthly)"
    return f"{name} ({ticker})"


# ---------------------------------------------------------------------------
# 5) THE CATALOGUE: group -> {display name: (ticker, description)}
# ---------------------------------------------------------------------------
@st.cache_data(ttl=86400, show_spinner=False)
def build_catalog() -> dict[str, dict[str, tuple[str, str]]]:
    catalog: dict[str, dict[str, tuple[str, str]]] = {g: {} for g in GROUPS}
    if eia_key():  # daily spot prices need the EIA key
        catalog = {"Spot prices (EIA, daily)": {}, **catalog}
        for series_id, (name, per) in EIA_SPOT.items():
            catalog["Spot prices (EIA, daily)"][f"{name} (spot)"] = (f"EIA:{series_id}", f"Spot price, EIA, daily, USD{per}.")
    for ticker, (name, group, label, _, note) in YAHOO.items():
        catalog[group][name] = (ticker, f"{note} Quoted in {label}.")
    for symbol, (name, exchange, group, per, note) in CHINA.items():
        unit = "points" if symbol in NOT_MONEY else f"CNY{per}"
        catalog[group][f"{name} ({exchange})"] = (f"CN:{symbol}", f"{note} {exchange} main contract, daily, {unit}.")
    table, units = load_wb_table()
    for name, unit in units.items():
        if "index" in name.lower():
            continue
        group = next((g for g, rule in WB_GROUP_RULES if re.search(rule, name)), None)
        if group:
            first = table[name].index[0].year
            catalog[group][f"{name} (World Bank)"] = (f"WB:{name}", f"World Bank monthly average, {unit}, since {first}.")
    return {g: items for g, items in catalog.items() if items}


def search_catalog(query: str, catalog: dict[str, dict[str, tuple[str, str]]], limit: int = 12) -> list[tuple[str, tuple[str, str, str]]]:
    """Menu entries whose name or description contains every word of the query (e.g. 'rubber', 'PET', 'silicone')."""
    words = query.lower().split()
    found = []
    for group, items in catalog.items():
        for name, (ticker, blurb) in items.items():
            haystack = f"{name} {blurb} {group}".lower()
            if all(w in haystack for w in words):
                found.append((f"{name} — {group}", (ticker, name, blurb)))
    return found[:limit]

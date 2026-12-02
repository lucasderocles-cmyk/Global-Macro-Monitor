# commodity_map.py : "Supply Map" dashboard.
# Shows WHO produces a commodity (energy, crops, metals) on a world map, with the top producers,
# their market share, how production evolved, the futures price when one exists, and, for crops,
# the latest USDA outlook (current marketing year, which is more recent than the FAO data).
#
# Data sources (all free, no API key):
#   - Our World in Data (OWID) CSV files, which republish
#       * Energy Institute Statistical Review (oil, gas, coal)
#       * FAO / FAOSTAT (crops, history by country)
#       * USGS Mineral Commodity Summaries + BGS World Mineral Statistics (metals, mined production)
#   - USDA PSD (Production, Supply and Distribution): crops, updated monthly, includes forecasts

import io  # treat a text string / bytes as if it were a file (needed by pandas.read_csv below)
import zipfile  # the USDA files come zipped
from concurrent.futures import ThreadPoolExecutor  # run two slow downloads at the same time
from dataclasses import dataclass  # a tidy way to describe one commodity

import numpy as np  # numerical helpers (we use log10 for the colour scale)
import pandas as pd  # tables of data
import pycountry  # turns 2-letter country codes (US) into names (United States)
import plotly.express as px  # high-level charts: world map, bars, lines
import requests  # downloads the files from the web
import streamlit as st  # the web-app framework

# Reuse helpers from data.py: price download, trailing return, and "x.xx%" formatting.
from data import format_pct, load_closes, trailing_return

# ---------------------------------------------------------------------------
# 1) UNITS. Every dataset is downloaded in a "base" unit (TWh for energy, tonnes for the rest).
#    To show another unit we simply multiply by a conversion factor.
#    Format: key -> (name shown in the menu, short suffix, factor from the base unit, auto_scale)
#    auto_scale=True means "tonnes" are displayed as t / kt / Mt depending on the size.
# ---------------------------------------------------------------------------
TOE_PER_TWH = 3.6 / 41.868  # 1 TWh = 3.6 PJ; 1 Mtoe = 41.868 PJ  ->  0.0860 Mtoe per TWh
BBL_PER_TOE = 7.33  # Energy Institute convention: 7.33 barrels per tonne of crude oil
DAYS = 365.25  # used to turn "per year" into "per day"
T_TO_OZ = 1e6 / 31.1034768  # troy ounces per tonne (32,150.7)
T_TO_LB = 2204.62262  # pounds per tonne

UNITS: dict[str, tuple[str, str, float, bool]] = {
    # --- energy (base: TWh) ---
    "TWh": ("Terawatt-hours (TWh)", "TWh", 1.0, False),
    "EJ": ("Exajoules (EJ)", "EJ", 0.0036, False),
    "Mtoe": ("Million tonnes of oil equivalent (Mtoe)", "Mtoe", TOE_PER_TWH, False),
    "Mtce": ("Million tonnes of coal equivalent (Mtce)", "Mtce", 3.6 / 29.3076, False),
    "mbd": ("Million barrels per day (mb/d)", "mb/d", TOE_PER_TWH * BBL_PER_TOE / DAYS, False),
    "mbbl": ("Million barrels per year", "M bbl", TOE_PER_TWH * BBL_PER_TOE, False),
    "bcm": ("Billion cubic metres (bcm)", "bcm", 0.1, False),  # 1 bcm of gas = 36 PJ = 10 TWh
    "bcfd": ("Billion cubic feet per day (bcf/d)", "bcf/d", 0.1 * 35.3147 / DAYS, False),
    # --- mass (base: tonnes) ---
    "t": ("Tonnes (auto: t / kt / Mt)", "t", 1.0, True),
    "kt": ("Thousand tonnes (kt)", "kt", 1e-3, False),
    "Mt": ("Million tonnes (Mt)", "Mt", 1e-6, False),
    # crops
    "bu_wheat": ("Million bushels (wheat, 60 lb)", "M bu", 1000 / 27.2155 / 1e6, False),
    "bu_soy": ("Million bushels (soybeans, 60 lb)", "M bu", 1000 / 27.2155 / 1e6, False),
    "bu_corn": ("Million bushels (corn, 56 lb)", "M bu", 1000 / 25.4012 / 1e6, False),
    "cwt": ("Million hundredweight (cwt, 100 lb)", "M cwt", 1000 / 45.3592 / 1e6, False),
    "bags": ("Million 60-kg bags", "M bags", 1000 / 60 / 1e6, False),
    # metals
    "Moz": ("Million troy ounces (Moz)", "Moz", T_TO_OZ / 1e6, False),
    "Blb": ("Billion pounds (Blb)", "Blb", T_TO_LB / 1e9, False),
    "Mlb_u3o8": ("Million lb of U3O8", "M lb U3O8", T_TO_LB * 1.17924 / 1e6, False),
    "kt_lce": ("Thousand tonnes of lithium carbonate equivalent", "kt LCE", 5.323 / 1e3, False),
}

# Short explanations shown under the controls when a converted unit is selected.
UNIT_NOTES: dict[str, str] = {
    "mbd": "Converted from energy content with the Energy Institute convention (7.33 barrels per tonne, "
    "41.868 GJ per tonne). 'Oil' here includes crude, condensate and NGLs, so it is higher than crude-only figures.",
    "mbbl": "Converted from energy content with the Energy Institute convention (7.33 barrels per tonne). "
    "Includes crude, condensate and NGLs.",
    "bcm": "Converted at 36 PJ (10 TWh) per billion cubic metres.",
    "bcfd": "Converted at 36 PJ (10 TWh) per bcm, and 35.31 bcf per bcm.",
    "Mtce": "1 tonne of coal equivalent = 29.31 GJ. Real coal tonnage differs by grade (lignite is lighter in energy).",
    "bu_wheat": "US bushel weights: wheat and soybeans 60 lb (27.2 kg), corn 56 lb (25.4 kg).",
    "bu_soy": "US bushel weights: wheat and soybeans 60 lb (27.2 kg), corn 56 lb (25.4 kg).",
    "bu_corn": "US bushel weights: wheat and soybeans 60 lb (27.2 kg), corn 56 lb (25.4 kg).",
    "cwt": "1 hundredweight = 100 lb (45.4 kg). FAO reports rice as paddy (unmilled) weight.",
    "bags": "Coffee trade unit: one bag = 60 kg of green coffee.",
    "Moz": "1 troy ounce = 31.1035 g.",
    "Mlb_u3o8": "Uranium metal x 1.1792 = U3O8 (the 'yellowcake' the market quotes), 2,204.6 lb per tonne.",
    "kt_lce": "Lithium metal x 5.323 = lithium carbonate equivalent (LCE).",
}


KBD_TO_TWH = 1e3 * DAYS / 1e6 / (TOE_PER_TWH * BBL_PER_TOE)  # thousand barrels/day -> TWh per year (0.58)


def convert(value, unit_key: str):
    """Convert a value (or a pandas column) from the base unit to the selected unit."""
    return value * UNITS[unit_key][2]


def format_number(x: float, unit_key: str) -> str:
    """Human-readable amount in the selected unit, e.g. 12,500,000 t -> '12.5 Mt'."""
    _, suffix, _, auto = UNITS[unit_key]
    if auto:  # tonnes: pick t / kt / Mt
        if abs(x) >= 1e6:
            return f"{x / 1e6:,.1f} Mt"
        if abs(x) >= 1e3:
            return f"{x / 1e3:,.1f} kt"
        return f"{x:,.0f} t"
    if abs(x) >= 100:
        text = f"{x:,.0f}"
    elif abs(x) >= 10:
        text = f"{x:,.1f}"
    elif abs(x) >= 1:
        text = f"{x:,.2f}"
    else:
        text = f"{x:,.3f}"
    return f"{text} {suffix}"


# ---------------------------------------------------------------------------
# 2) CATALOG: every commodity we can show.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Commodity:
    url: str  # OWID csv with production by country
    base: str  # unit of the downloaded data: "TWh" or "t"
    units: tuple[str, ...]  # unit keys offered in the menu (first = default)
    ticker: str | None = None  # futures ticker, only used to show the current price
    usda: tuple[str, str, float] | None = None  # (USDA csv, USDA commodity name, tonnes per USDA unit)


OWID = "https://ourworldindata.org/grapher"


def _chart(slug: str) -> str:
    # URL of a standard OWID chart exported as CSV (short column names = easier to read in pandas).
    return f"{OWID}/{slug}.csv?v=1&csvType=full&useColumnShortNames=true"


def _mineral(mineral: str) -> str:
    # URL of the OWID "minerals" explorer: mined production, in tonnes, for one mineral.
    return (
        f"{OWID}/minerals.csv?v=1&csvType=full&useColumnShortNames=true"
        f"&measure=absolute&metric=production&mineral={mineral}&type=mine"
    )


GRAINS, OILSEEDS, COFFEE = "psd_grains_pulses", "psd_oilseeds", "psd_coffee"  # USDA file names

CATALOG: dict[str, dict] = {
    "Energy": {
        "source": "Energy Institute Statistical Review of World Energy, via Our World in Data. "
        "Measured in energy content (TWh), so oil, gas and coal can be compared.",
        "items": {
            "Crude oil": Commodity(_chart("oil-production-by-country"), "TWh", ("mbd", "mbbl", "Mtoe", "EJ", "TWh"), "CL=F"),
            "Natural gas": Commodity(_chart("gas-production-by-country"), "TWh", ("bcm", "bcfd", "EJ", "TWh"), "NG=F"),
            "Coal": Commodity(_chart("coal-production-by-country"), "TWh", ("Mtce", "Mtoe", "EJ", "TWh")),
        },
    },
    "Agriculture": {
        "source": "FAO (FAOSTAT), via Our World in Data: calendar-year production by country, history. "
        "USDA PSD: marketing-year estimates and forecasts, updated monthly.",
        "items": {
            "Wheat": Commodity(_chart("wheat-production"), "t", ("bu_wheat", "Mt", "t"), "ZW=F", (GRAINS, "Wheat", 1000)),
            "Maize (corn)": Commodity(_chart("maize-production"), "t", ("bu_corn", "Mt", "t"), "ZC=F", (GRAINS, "Corn", 1000)),
            "Rice": Commodity(_chart("rice-production"), "t", ("Mt", "cwt", "t"), "ZR=F", (GRAINS, "Rice, Milled", 1000)),
            "Soybeans": Commodity(_chart("soybean-production"), "t", ("bu_soy", "Mt", "t"), "ZS=F", (OILSEEDS, "Oilseed, Soybean", 1000)),
            "Coffee": Commodity(_chart("coffee-bean-production"), "t", ("bags", "Mt", "Blb", "t"), "KC=F", (COFFEE, "Coffee, Green", 60)),
            "Cocoa": Commodity(_chart("cocoa-bean-production"), "t", ("Mt", "kt", "t"), "CC=F"),
            "Sugar cane": Commodity(_chart("sugar-cane-production"), "t", ("Mt", "t"), "SB=F"),
            "Palm oil": Commodity(_chart("palm-oil-production"), "t", ("Mt", "kt", "t"), None, (OILSEEDS, "Oil, Palm", 1000)),
            "Sunflower seed": Commodity(_chart("sunflower-seed-production"), "t", ("Mt", "kt", "t"), None, (OILSEEDS, "Oilseed, Sunflowerseed", 1000)),
            "Bananas": Commodity(_chart("banana-production"), "t", ("Mt", "t")),
        },
    },
    "Metals & minerals": {
        "source": "USGS Mineral Commodity Summaries and BGS World Mineral Statistics, via Our World in Data. "
        "Mined (not refined) production, in tonnes of metal content; the latest year is a USGS estimate. "
        "Only countries reported by USGS/BGS appear, so small producers may be missing.",
        "items": {
            "Copper": Commodity(_mineral("copper"), "t", ("t", "Blb", "kt"), "HG=F"),
            "Gold": Commodity(_mineral("gold"), "t", ("Moz", "t"), "GC=F"),
            "Silver": Commodity(_mineral("silver"), "t", ("Moz", "t"), "SI=F"),
            "Zinc": Commodity(_mineral("zinc"), "t", ("t", "Blb", "kt")),
            "Nickel": Commodity(_mineral("nickel"), "t", ("t", "Blb", "kt")),
            "Tin": Commodity(_mineral("tin"), "t", ("t", "Blb", "kt")),
            "Bauxite (aluminium ore)": Commodity(_mineral("bauxite"), "t", ("t", "kt")),
            "Lithium": Commodity(_mineral("lithium"), "t", ("t", "kt_lce")),
            "Cobalt": Commodity(_mineral("cobalt"), "t", ("t", "kt")),
            "Rare earths": Commodity(_mineral("rare_earths"), "t", ("t", "kt")),
            "Manganese": Commodity(_mineral("manganese"), "t", ("t", "kt")),
            "Uranium": Commodity(_mineral("uranium"), "t", ("Mlb_u3o8", "t")),
        },
    },
}

# Brand colours used by the rest of the app.
RED = "#E63946"
GREY_BLUE = "#7F8FA6"
LINE_COLORS = [RED, "#5DADE2", "#F4A261", "#2A9D8F", "#9B5DE5"]
MAP_SCALE = ["#FDE8EA", RED, "#5C0A12"]  # light pink -> red -> dark red


# ---------------------------------------------------------------------------
# 3) DATA LOADING (cached: this data changes slowly)
# ---------------------------------------------------------------------------
@st.cache_data(ttl=86400, show_spinner="Downloading production data...")
def load_production(url: str) -> pd.DataFrame:
    """Return one row per (country, year) with columns: country, iso3, year, value."""
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=60)
    resp.raise_for_status()  # raise an error if the download failed (404, 500...)
    df = pd.read_csv(io.StringIO(resp.text))
    # The last column holds the production value, but its name differs per commodity: rename it.
    df = df.rename(columns={df.columns[-1]: "value", "entity": "country", "code": "iso3"})
    # Keep real rows only: need a country code and a value.
    df = df.dropna(subset=["iso3", "value"])
    # Keep real countries only. Their code is exactly 3 capital letters (FRA, USA...).
    # Aggregates ("World", "Middle East (EI)", "Asia (FAO)"...) use codes like OWID_WRL, EI_MEA or
    # FAO_ASI, and would be counted twice if we kept them.
    df = df[df["iso3"].str.fullmatch(r"[A-Z]{3}")]
    return df[["country", "iso3", "year", "value"]]


@st.cache_data(ttl=21600, show_spinner="Downloading USDA outlook...")
def load_usda(file: str, commodity: str, tonnes_per_unit: float) -> pd.DataFrame:
    """USDA PSD rows for one commodity: country, my (marketing year), attribute, tonnes."""
    url = f"https://apps.fas.usda.gov/psdonline/downloads/{file}_csv.zip"
    resp = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:  # the zip holds a single csv
        df = pd.read_csv(
            zf.open(zf.namelist()[0]),
            encoding="latin-1",
            usecols=["Commodity_Description", "Country_Name", "Market_Year", "Attribute_Description", "Value"],
        )
    # Keep only what we use: this commodity, and three attributes (the others are in hectares, imports...).
    df = df[
        (df["Commodity_Description"] == commodity)
        & df["Attribute_Description"].isin(["Production", "Ending Stocks", "Domestic Consumption"])
        & (df["Country_Name"] != "World")
    ]
    df = df.assign(tonnes=df["Value"] * tonnes_per_unit)  # USDA unit (1000 MT, 1000 bags) -> tonnes
    return df.rename(
        columns={"Country_Name": "country", "Market_Year": "my", "Attribute_Description": "attribute"}
    )[["country", "my", "attribute", "tonnes"]]


JODI_FILES = [  # JODI changes the name of the current-year file, so we try both spellings
    "https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/{year}.csv",
    "https://www.jodidata.org/_resources/files/downloads/oil-data/annual-csv/primary/primaryyear{year}.csv",
]


@st.cache_data(ttl=21600, show_spinner="Downloading JODI monthly oil data...")
def load_jodi_oil() -> pd.DataFrame:
    """Monthly oil production by country (thousand barrels/day) from JODI. Columns: iso2, month, product, kbd."""
    this_year = pd.Timestamp.today().year
    frames = []
    for year in (this_year - 1, this_year):  # last year too, so we can compare with the same month a year ago
        for pattern in JODI_FILES:
            resp = requests.get(pattern.format(year=year), headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
            if resp.status_code == 200 and resp.content.startswith(b"REF_AREA"):  # a missing file returns an HTML page
                df = pd.read_csv(
                    io.BytesIO(resp.content),
                    dtype=str,
                    usecols=["REF_AREA", "TIME_PERIOD", "ENERGY_PRODUCT", "FLOW_BREAKDOWN", "UNIT_MEASURE", "OBS_VALUE"],
                )
                # INDPROD = indigenous production; KBD = thousand barrels per day.
                df = df[
                    (df["FLOW_BREAKDOWN"] == "INDPROD")
                    & (df["UNIT_MEASURE"] == "KBD")
                    & df["ENERGY_PRODUCT"].isin(["CRUDEOIL", "TOTCRUDE"])
                ]
                frames.append(df)
                break
    if not frames:
        raise ValueError("JODI files not reachable")
    d = pd.concat(frames)
    d["kbd"] = pd.to_numeric(d["OBS_VALUE"], errors="coerce")  # "-" and "x" mean "no data" -> NaN
    d = d.dropna(subset=["kbd"])
    d["month"] = pd.to_datetime(d["TIME_PERIOD"] + "-01")
    return d.rename(columns={"REF_AREA": "iso2", "ENERGY_PRODUCT": "product"})[["iso2", "month", "product", "kbd"]]


def _country_name(iso2: str) -> str:
    country = pycountry.countries.get(alpha_2=iso2)
    return (getattr(country, "common_name", None) or country.name) if country else iso2


# ---------------------------------------------------------------------------
# 4) SMALL HELPERS
# ---------------------------------------------------------------------------
def _default_year(df: pd.DataFrame) -> int:
    # The latest year is sometimes preliminary: only the biggest producers are reported. That is fine
    # as long as the total is close to the previous year (small countries weigh little), so we pick
    # the latest year whose total is at least 90% of the previous year's total.
    totals = df.groupby("year")["value"].sum()
    for year in sorted(totals.index, reverse=True):
        if year - 1 not in totals.index or totals[year] >= 0.9 * totals[year - 1]:
            return int(year)
    return int(totals.index.max())


def _yoy_change(df: pd.DataFrame, year: int) -> float | None:
    # Year-over-year change of total production, using only countries reported in BOTH years
    # (otherwise a country appearing in the data would look like growth).
    now = df[df["year"] == year].set_index("iso3")["value"]
    before = df[df["year"] == year - 1].set_index("iso3")["value"]
    common = now.index.intersection(before.index)
    if len(common) == 0 or before[common].sum() == 0:
        return None
    return float(now[common].sum() / before[common].sum() - 1)


def _my_label(my: int) -> str:
    return f"{my}/{str(my + 1)[-2:]}"  # marketing year 2026 -> "2026/27"


def _usda_latest_label(com: Commodity) -> str | None:
    # Label of the newest USDA marketing year, or None if USDA is unavailable (never crash the page).
    try:
        return _my_label(int(load_usda(*com.usda)["my"].max()))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 5) USDA OUTLOOK PANEL (crops only)
# ---------------------------------------------------------------------------
def render_usda_outlook(com: Commodity, unit_key: str) -> None:
    file, usda_name, tonnes_per_unit = com.usda
    try:
        usda = load_usda(file, usda_name, tonnes_per_unit)
    except Exception as exc:
        st.info(f"USDA outlook unavailable right now: {exc}")
        return

    prod = usda[usda["attribute"] == "Production"]
    latest = int(prod["my"].max())
    previous = latest - 1

    def world(attribute: str, my: int) -> float:
        rows = usda[(usda["attribute"] == attribute) & (usda["my"] == my)]
        return float(rows["tonnes"].sum())

    prod_now, prod_before = world("Production", latest), world("Production", previous)
    stocks_now, stocks_before = world("Ending Stocks", latest), world("Ending Stocks", previous)
    use_now, use_before = world("Domestic Consumption", latest), world("Domestic Consumption", previous)

    st.subheader(f"Latest outlook (USDA), marketing year {_my_label(latest)}")
    st.caption(
        f"Marketing year {_my_label(latest)} is a USDA projection, updated monthly. It is more recent than the "
        "FAO history above, but a marketing year is not a calendar year, so totals can differ slightly."
    )
    if usda_name == "Rice, Milled":  # FAO counts unmilled (paddy) rice, USDA counts milled rice (~2/3 of the weight)
        st.caption("USDA reports milled rice while FAO reports paddy (unmilled) rice, so USDA totals are much lower.")

    metrics = [
        (
            f"World production {_my_label(latest)}",
            format_number(convert(prod_now, unit_key), unit_key),
            f"{(prod_now / prod_before - 1) * 100:+.1f}% vs {_my_label(previous)}" if prod_before else None,
        ),
        (
            "World ending stocks",
            format_number(convert(stocks_now, unit_key), unit_key),
            f"{(stocks_now / stocks_before - 1) * 100:+.1f}% vs {_my_label(previous)}" if stocks_before else None,
        ),
    ]
    if use_now and use_before:  # stocks-to-use = share of a year's consumption that sits in storage
        ratio_now, ratio_before = stocks_now / use_now * 100, stocks_before / use_before * 100
        metrics.append(
            ("Stocks-to-use ratio", f"{ratio_now:.1f}%", f"{ratio_now - ratio_before:+.1f} pts vs {_my_label(previous)}")
        )
    for col, (label, value, delta) in zip(st.columns(len(metrics)), metrics):
        col.metric(label, value, delta, delta_color="off")

    # Top-10 producers, previous vs latest marketing year, side by side.
    top = prod[prod["my"] == latest].nlargest(10, "tonnes")["country"].tolist()
    chart_df = prod[prod["country"].isin(top) & prod["my"].isin([previous, latest])].copy()
    chart_df["conv"] = convert(chart_df["tonnes"], unit_key)
    chart_df["Marketing year"] = chart_df["my"].map(_my_label)
    chart_df["country"] = pd.Categorical(chart_df["country"], categories=top[::-1], ordered=True)
    bars = px.bar(
        chart_df.sort_values("country"),
        x="conv",
        y="country",
        color="Marketing year",
        barmode="group",
        orientation="h",
        color_discrete_map={_my_label(previous): GREY_BLUE, _my_label(latest): RED},
        category_orders={"Marketing year": [_my_label(previous), _my_label(latest)]},
    )
    bars.update_layout(
        xaxis_title=UNITS[unit_key][1],
        yaxis_title=None,
        legend_title=None,
        legend=dict(orientation="h", y=1.08),
        margin=dict(l=0, r=0, t=10, b=0),
        height=460,
    )
    bars.update_yaxes(automargin=True)
    st.plotly_chart(bars, width="stretch")
    st.caption("The European Union is reported by USDA as one block, so it appears as a single bar.")


# ---------------------------------------------------------------------------
# 5a) WORLD MAP HELPER (used by the annual page and by the monthly EIA panel)
# ---------------------------------------------------------------------------
def _country_map(cur: pd.DataFrame, unit_key: str, log_scale: bool, height: int = 520):
    """Choropleth of cur (needs columns iso3, country, conv, label, share)."""
    cur = cur.assign(shade=np.log10(cur["conv"]) if log_scale else cur["conv"])  # column that drives the colour
    fig = px.choropleth(
        cur,
        locations="iso3",  # ISO-3 country code tells plotly which country to colour
        color="shade",
        hover_name="country",
        hover_data={"iso3": False, "shade": False, "label": True, "share": ":.1f"},
        labels={"label": "Production", "share": "Share of total (%)"},
        color_continuous_scale=MAP_SCALE,
        projection="natural earth",
    )
    fig.update_geos(
        showframe=False,
        lataxis_range=[-58, 84],  # crop Antarctica: more room for the continents
        showcoastlines=True,
        coastlinecolor="rgba(160,160,160,0.45)",
        showcountries=True,
        countrycolor="rgba(160,160,160,0.30)",
        landcolor="rgba(150,150,150,0.20)",  # countries with no data stay light grey, visible on a black page
        showocean=False,
        showlakes=False,
        bgcolor="rgba(0,0,0,0)",
    )
    fig.update_layout(
        margin=dict(l=0, r=0, t=0, b=0),
        height=height,
        paper_bgcolor="rgba(0,0,0,0)",
        coloraxis_colorbar=dict(title="" if UNITS[unit_key][3] else UNITS[unit_key][1], thickness=12, len=0.7),
    )
    if log_scale:  # the colour value is log10(production): relabel the colour bar in real units
        lo, hi = int(np.floor(cur["shade"].min())), int(np.ceil(cur["shade"].max()))
        ticks = list(range(lo, hi + 1))
        fig.update_coloraxes(
            colorbar=dict(tickvals=ticks, ticktext=[format_number(10.0**t, unit_key) for t in ticks])
        )
    return fig


# ---------------------------------------------------------------------------
# 5a') MONTHLY OIL PANEL (EIA), needs a free API key in .streamlit/secrets.toml
# ---------------------------------------------------------------------------
def _eia_key() -> str | None:
    try:
        key = st.secrets["EIA_API_KEY"]  # raises if there is no secrets file or no such key
    except Exception:
        return None
    return key if key and key != "votre_cle_ici" else None


def _eia_fetch(_api_key: str, product: str) -> pd.DataFrame:
    """Monthly oil production (thousand barrels/day) by country and region from the EIA. The leading
    underscore on _api_key tells Streamlit not to use the key when it builds the cache entry."""
    start = (pd.Timestamp.today() - pd.DateOffset(months=27)).strftime("%Y-%m")
    rows, offset = [], 0
    while True:  # the API returns at most 5000 rows per call, so we page through the results
        resp = requests.get(
            "https://api.eia.gov/v2/international/data/",
            params={
                "api_key": _api_key,
                "frequency": "monthly",
                "data[0]": "value",
                "facets[productId][]": product,  # 57 = crude incl. lease condensate, 53 = all petroleum liquids
                "facets[activityId][]": "1",  # 1 = production
                "facets[unit][]": "TBPD",  # thousand barrels per day
                "start": start,
                "length": 5000,
                "offset": offset,
            },
            timeout=90,
        )
        resp.raise_for_status()
        body = resp.json()["response"]
        rows += body["data"]
        offset += 5000
        if offset >= int(body["total"]):
            break
    df = pd.DataFrame(rows)
    df["kbd"] = pd.to_numeric(df["value"], errors="coerce")
    df = df.dropna(subset=["kbd"])
    df["month"] = pd.to_datetime(df["period"] + "-01")
    return df.rename(
        columns={"countryRegionId": "iso3", "countryRegionName": "country", "countryRegionTypeName": "kind"}
    )[["iso3", "country", "kind", "month", "kbd"]]


@st.cache_data(ttl=21600, show_spinner="Downloading EIA monthly oil data...")
def load_eia_oil(_api_key: str, product: str) -> pd.DataFrame:
    return _eia_fetch(_api_key, product)


@st.cache_data(ttl=21600, show_spinner=False)
def load_eia_crude_ngpl(_api_key: str) -> pd.DataFrame:
    """Monthly crude oil (incl. lease condensate) + natural gas plant liquids by country, in thousand barrels/day.
    Together they match the Energy Institute's "oil" definition much better than crude alone."""
    with ThreadPoolExecutor(max_workers=2) as pool:  # the EIA is slow: ask for both products at once
        crude, ngpl = pool.map(lambda product: _eia_fetch(_api_key, product), ["57", "58"])

    def countries(d: pd.DataFrame) -> pd.Series:
        d = d[(d["kind"] == "Country") & d["iso3"].str.fullmatch(r"[A-Z]{3}")]
        return d.set_index(["iso3", "country", "month"])["kbd"]

    return countries(crude).add(countries(ngpl), fill_value=0).reset_index()


def eia_nowcast(oil: pd.DataFrame, api_key: str, year: int) -> tuple[pd.DataFrame, pd.Timestamp]:
    """Estimate of `year` for oil, before the Energy Institute publishes it. For every country:
    its official level of year-1  x  the change the EIA shows between the same months of year-1 and year."""
    monthly = load_eia_crude_ngpl(api_key)
    latest = monthly.loc[monthly["month"].dt.year == year, "month"].max()  # newest month the EIA has
    if pd.isna(latest):
        raise ValueError("The EIA has no month for this year yet")

    def average(y: int) -> pd.Series:  # mean daily production over January..latest month of year y
        rows = monthly[(monthly["month"].dt.year == y) & (monthly["month"].dt.month <= latest.month)]
        return rows.groupby("iso3")["kbd"].mean()

    growth = (average(year) / average(year - 1)).replace([np.inf, -np.inf], np.nan).dropna()
    est = oil[oil["year"] == year - 1].set_index("iso3").join(growth.rename("growth"), how="inner")
    est["value"] = est["value"] * est["growth"]
    est["year"] = year
    return est.reset_index()[["country", "iso3", "year", "value"]], latest


def render_eia_oil_panel(api_key: str, unit_key: str, log_scale: bool) -> bool:
    """Draw the EIA monthly panel. Returns False (and draws nothing but a note) if the data cannot be loaded."""
    st.subheader("Latest monthly data (EIA)")
    scope = st.segmented_control(
        "Oil definition", ["Crude oil only", "Crude + NGL & other"], default="Crude oil only", required=True, key="cm_eia_scope"
    )
    try:
        d = load_eia_oil(api_key, "57" if scope == "Crude oil only" else "53")
    except Exception:  # never show the error text: it could contain the API key
        st.info("EIA data could not be loaded (key invalid or EIA unreachable). Showing JODI data instead.")
        return False

    countries = d[(d["kind"] == "Country") & d["iso3"].str.fullmatch(r"[A-Z]{3}")]
    world = d[d["country"] == "World"].set_index("month")["kbd"]
    months = sorted(countries["month"].unique())
    month = st.select_slider("Month", options=months, value=months[-1], format_func=lambda m: f"{m:%b %Y}", key="cm_eia_month")

    cur = countries[(countries["month"] == month) & (countries["kbd"] > 0)].copy()
    cur["conv"] = convert(cur["kbd"] * KBD_TO_TWH, unit_key)
    world_now = float(world.get(month, cur["kbd"].sum()))  # use the EIA world total when it exists
    cur["share"] = cur["kbd"] / world_now * 100
    cur["label"] = cur["conv"].map(lambda v: format_number(v, unit_key))
    cur = cur.sort_values("conv", ascending=False)

    def change(base: pd.Timestamp) -> str | None:
        before = world.get(base)
        return f"{(world_now / before - 1) * 100:+.1f}%" if before else None

    mom, yoy = change(month - pd.DateOffset(months=1)), change(month - pd.DateOffset(years=1))
    st.caption(
        f"EIA International, monthly, newest month: {max(months):%B %Y}. For the most recent months the EIA mixes "
        "reported figures and its own estimates, so expect revisions."
    )
    metrics = [
        (
            f"World production ({month:%b %Y})",
            format_number(convert(world_now * KBD_TO_TWH, unit_key), unit_key),
            " · ".join(x for x in (f"{mom} vs prev. month" if mom else None, f"{yoy} YoY" if yoy else None) if x) or None,
        ),
        ("Top producer", cur.iloc[0]["country"], f"{cur.iloc[0]['share']:.1f}% of world"),
        ("Top-3 share", f"{cur['share'].head(3).sum():.1f}%", f"{len(cur)} producing countries"),
    ]
    for col, (label, value, delta) in zip(st.columns(len(metrics)), metrics):
        col.metric(label, value, delta, delta_color="off")

    st.plotly_chart(_country_map(cur, unit_key, log_scale, height=450), width="stretch")

    bar_col, trend_col = st.columns(2)
    with bar_col:
        st.subheader(f"Top 10 producers, {month:%b %Y}")
        top10 = cur.head(10).iloc[::-1]
        bars = px.bar(top10, x="conv", y="country", orientation="h", text="label", color_discrete_sequence=[RED])
        bars.update_traces(textposition="outside", cliponaxis=False)
        bars.update_layout(
            xaxis_title=None, yaxis_title=None, xaxis_visible=False, margin=dict(l=0, r=90, t=10, b=0), height=400
        )
        bars.update_yaxes(automargin=True)
        st.plotly_chart(bars, width="stretch")
    with trend_col:
        st.subheader("Monthly production, top 5")
        history = countries[countries["iso3"].isin(cur["iso3"].head(5))].sort_values("month").copy()
        history["conv"] = convert(history["kbd"] * KBD_TO_TWH, unit_key)
        lines = px.line(history, x="month", y="conv", color="country", color_discrete_sequence=LINE_COLORS)
        lines.update_layout(
            xaxis_title=None,
            yaxis_title=UNITS[unit_key][1],
            legend_title=None,
            legend=dict(orientation="h", y=-0.15),
            margin=dict(l=0, r=0, t=10, b=0),
            height=400,
        )
        st.plotly_chart(lines, width="stretch")
    st.caption("Source: U.S. Energy Information Administration (EIA), International Energy Statistics, monthly.")
    return True


# ---------------------------------------------------------------------------
# 5b) MONTHLY OIL PANEL (JODI), the freshest public country-level oil data
# ---------------------------------------------------------------------------
def render_jodi_panel(unit_key: str) -> None:
    try:
        d = load_jodi_oil()
    except Exception as exc:
        st.info(f"JODI monthly data unavailable right now: {exc}")
        return

    st.subheader("Latest monthly data (JODI)")
    scope = st.segmented_control(
        "Oil definition", ["Crude oil only", "Crude + NGL & other"], default="Crude oil only", required=True, key="cm_jodi_scope"
    )
    d = d[d["product"] == ("CRUDEOIL" if scope == "Crude oil only" else "TOTCRUDE")]

    # Each country reports with its own delay, so we take every country's most recent month...
    latest = d.loc[d.groupby("iso2")["month"].idxmax()].copy()
    newest = latest["month"].max()
    latest = latest[latest["month"] >= newest - pd.DateOffset(months=3)]  # ...and drop countries that stopped reporting
    # Same month one year earlier, to show the year-over-year change.
    wanted = latest[["iso2", "month"]].assign(month=lambda x: x["month"] - pd.DateOffset(years=1))
    year_ago = wanted.merge(d[["iso2", "month", "kbd"]], on=["iso2", "month"], how="left").set_index("iso2")["kbd"]
    latest = latest.set_index("iso2")
    latest["yoy"] = latest["kbd"] / year_ago.reindex(latest.index) - 1
    latest = latest.reset_index()
    latest["country"] = latest["iso2"].map(_country_name)
    latest["conv"] = convert(latest["kbd"] * KBD_TO_TWH, unit_key)  # kb/d -> the unit chosen above
    latest["asof"] = latest["month"].dt.strftime("%b %Y")
    latest = latest.sort_values("conv", ascending=False)
    latest["label"] = latest.apply(
        lambda r: f"{format_number(r['conv'], unit_key)} · {r['asof']}"
        + (f" · {r['yoy'] * 100:+.1f}% YoY" if pd.notna(r["yoy"]) else ""),
        axis=1,
    )

    st.caption(
        f"Monthly production, latest month reported by each country (newest: {newest:%B %Y}). This is months more "
        "recent than the annual map above, but it is incomplete: Russia, Iraq, the UAE, Iran, Angola and Qatar publish no "
        "monthly production in JODI's public files, so there is no world total here and the ranking only covers "
        f"the {len(latest)} countries that report."
    )
    bar_col, trend_col = st.columns(2)
    with bar_col:
        top = latest.head(12).iloc[::-1]
        bars = px.bar(top, x="conv", y="country", orientation="h", text="label", color_discrete_sequence=[RED])
        bars.update_traces(textposition="outside", cliponaxis=False)
        bars.update_layout(
            xaxis_title=None, yaxis_title=None, xaxis_visible=False, margin=dict(l=0, r=200, t=10, b=0), height=470
        )
        bars.update_yaxes(automargin=True)
        st.plotly_chart(bars, width="stretch")
    with trend_col:
        top5 = latest["iso2"].head(5).tolist()
        history = d[d["iso2"].isin(top5)].assign(country=lambda x: x["iso2"].map(_country_name)).sort_values("month")
        history["conv"] = convert(history["kbd"] * KBD_TO_TWH, unit_key)
        lines = px.line(history, x="month", y="conv", color="country", color_discrete_sequence=LINE_COLORS)
        lines.update_layout(
            xaxis_title=None,
            yaxis_title=UNITS[unit_key][1],
            legend_title=None,
            legend=dict(orientation="h", y=-0.15),
            margin=dict(l=0, r=0, t=10, b=0),
            height=470,
        )
        st.plotly_chart(lines, width="stretch")
    st.caption("Source: JODI Oil World Database (Joint Organisations Data Initiative), monthly, reported by governments.")


# ---------------------------------------------------------------------------
# 6) THE PAGE
# ---------------------------------------------------------------------------
def render_commodity_map() -> None:
    st.title("Supply Map")
    st.caption("Who produces what: pick a commodity and a unit, then explore the map, the top producers and the trend.")

    # --- Controls: category + commodity ---
    cat_col, com_col = st.columns(2)
    category = cat_col.segmented_control(
        "Category", list(CATALOG), default="Energy", required=True, key="cm_category"
    )
    items = CATALOG[category]["items"]
    # The key includes the category so each category remembers its own selection.
    commodity = com_col.selectbox("Commodity", list(items), key=f"cm_commodity_{category}")
    com: Commodity = items[commodity]

    try:
        df = load_production(com.url)
    except Exception as exc:
        st.error(f"Could not load production data for {commodity}: {exc}")
        st.stop()

    # --- Controls: year + unit + colour scale ---
    years = sorted(int(y) for y in df["year"].unique())
    default_year = _default_year(df)
    # Oil only: the Energy Institute has not published the current year yet, but the EIA monthly data (needs the key) lets
    # us offer an estimate for it.
    eia_key = _eia_key() if commodity == "Crude oil" else None
    nowcast_year = years[-1] + 1 if eia_key and years[-1] == pd.Timestamp.today().year - 1 else None
    if nowcast_year:
        years = years + [nowcast_year]
    year_col, unit_col, scale_col = st.columns([3, 2, 1.3])
    if len(years) > 1:
        year = year_col.select_slider(
            "Year", options=years, value=default_year, key=f"cm_year_{category}_{commodity}",
            format_func=lambda y: f"{y} (estimate)" if y == nowcast_year else str(y),
        )
    else:
        year = years[0]
    unit_key = unit_col.selectbox(
        "Unit",
        com.units,
        format_func=lambda k: UNITS[k][0],  # show the long name in the menu
        key=f"cm_unit_{commodity}",  # each commodity remembers its own unit
    )
    log_scale = (
        scale_col.segmented_control(
            "Colour scale",
            ["Log", "Linear"],
            default="Log",
            required=True,
            key="cm_scale",
            help="Log: small producers stay visible. Linear: the biggest producers dominate the colours.",
        )
        == "Log"
    )
    if unit_key in UNIT_NOTES:
        st.caption(UNIT_NOTES[unit_key])

    # --- Oil estimate for the current year, built from the EIA monthly data ---
    if nowcast_year and year == nowcast_year:
        try:
            with st.spinner(f"Building the {nowcast_year} estimate from EIA monthly data (about a minute the first time)..."):
                estimate, latest = eia_nowcast(df, eia_key, nowcast_year)
            df = pd.concat([df, estimate], ignore_index=True)
            st.info(
                f"{nowcast_year} is an estimate, not an official annual figure. For each country: its Energy Institute {nowcast_year - 1} level "
                f"multiplied by the change the EIA reports between January-{latest:%B} {nowcast_year - 1} and the same months of {nowcast_year}."
            )
        except Exception:  # never show the error text: it could contain the API key
            st.warning(f"The {nowcast_year} estimate could not be built (EIA unreachable). Showing {nowcast_year - 1}, the last official year.")
            year = nowcast_year - 1

    # --- Data for the selected year, converted to the selected unit ---
    df = df.assign(conv=convert(df["value"], unit_key))
    cur = df[(df["year"] == year) & (df["value"] > 0)].copy()  # countries producing nothing are not shaded
    if cur.empty:
        st.warning("No production reported for this year.")
        st.stop()
    prev_count = df[(df["year"] == year - 1) & (df["value"] > 0)]["iso3"].nunique()
    if prev_count and len(cur) < 0.6 * prev_count:
        st.info(
            f"{year} is preliminary: only {len(cur)} countries are reported so far (the largest producers), "
            f"versus {prev_count} the year before."
        )
    total = float(cur["conv"].sum())
    cur["share"] = cur["conv"] / total * 100  # % of the total of reported countries
    cur["label"] = cur["conv"].map(lambda v: format_number(v, unit_key))
    cur = cur.sort_values("conv", ascending=False)
    top = cur.iloc[0]
    top3_share = float(cur["share"].head(3).sum())
    yoy = _yoy_change(df, year)

    # --- KPI row ---
    metrics = [
        ("Total production", format_number(total, unit_key), f"{yoy * 100:+.1f}% vs {year - 1}" if yoy is not None else None),
        ("Top producer", top["country"], f"{top['share']:.1f}% of total"),
        ("Top-3 share", f"{top3_share:.1f}%", f"{len(cur)} producing countries"),
    ]
    if com.ticker:  # futures price + 1-year return, when a liquid contract exists
        try:
            closes = load_closes(com.ticker)
            ret = trailing_return(closes, False, years=1)
            metrics.append((f"Futures price ({com.ticker})", f"{float(closes.iloc[-1]):,.2f}", f"{format_pct(ret)} 1Y"))
        except Exception:
            pass
    for col, (label, value, delta) in zip(st.columns(len(metrics)), metrics):
        # delta_color="off" keeps the small text grey (a share or a change is not "good" or "bad").
        col.metric(label, value, delta, delta_color="off")
    if com.usda and year == years[-1]:
        label = _usda_latest_label(com)
        if label:
            st.caption(f"Newer data for this crop: see the USDA outlook below (marketing year {label}).")

    # --- World map ---
    st.plotly_chart(_country_map(cur, unit_key, log_scale), width="stretch")

    # --- Top-10 bars + trend of top-5 ---
    bar_col, trend_col = st.columns(2)
    with bar_col:
        st.subheader(f"Top 10 producers, {year}")
        top10 = cur.head(10).iloc[::-1]  # reversed so the largest bar ends up on top
        bars = px.bar(
            top10, x="conv", y="country", orientation="h", text="label", color_discrete_sequence=[RED]
        )
        bars.update_traces(textposition="outside", cliponaxis=False)
        bars.update_layout(
            xaxis_title=None,
            yaxis_title=None,
            xaxis_visible=False,
            margin=dict(l=0, r=90, t=10, b=0),  # right margin leaves room for the value labels
            height=400,
        )
        bars.update_yaxes(automargin=True)  # grow the left margin so long country names fit
        st.plotly_chart(bars, width="stretch")
    with trend_col:
        st.subheader("Production over time, top 5")
        top5 = cur["iso3"].head(5).tolist()
        history = df[df["iso3"].isin(top5)].sort_values("year")
        lines = px.line(
            history, x="year", y="conv", color="country", color_discrete_sequence=LINE_COLORS
        )
        lines.update_layout(
            xaxis_title=None,
            yaxis_title=UNITS[unit_key][1],
            legend_title=None,
            legend=dict(orientation="h", y=-0.15),
            margin=dict(l=0, r=0, t=10, b=0),
            height=400,
        )
        st.plotly_chart(lines, width="stretch")

    # --- Latest USDA outlook (crops with a USDA series) ---
    if com.usda:
        st.divider()
        render_usda_outlook(com, unit_key)

    # --- Latest monthly oil data: EIA (complete) if an API key is set, otherwise JODI (partial) ---
    if commodity == "Crude oil":
        st.divider()
        key = _eia_key()
        if not (key and render_eia_oil_panel(key, unit_key, log_scale)):
            if not key:
                st.info("For complete monthly oil data, add a free EIA_API_KEY to .streamlit/secrets.toml. Showing JODI data instead.")
            render_jodi_panel(unit_key)

    # --- Full table + sources ---
    with st.expander("Data table"):
        st.dataframe(
            cur[["country", "conv", "share"]].rename(
                columns={"country": "Country", "conv": f"Production ({UNITS[unit_key][1]})", "share": "Share of total"}
            ),
            hide_index=True,
            width="stretch",
            column_config={"Share of total": st.column_config.NumberColumn(format="%.1f%%")},
        )
    st.caption(
        f"Source: {CATALOG[category]['source']} "
        "Shares are computed on the sum of reported countries. Production is not the same as exports or reserves."
    )

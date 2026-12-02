# risk_monitor.py : "Risk Monitor" dashboard.
# Tracks natural disasters, armed conflict and political unrest, and links them to commodity supply.
#
# Four views:
#   Live                 what is happening right now (refreshes by itself every minute)
#   Natural disasters    GDACS alerts with a time window and a clickable map
#   Conflict & unrest    GDELT news events with a time window and a clickable map
#   Commodity exposure   top producers of a commodity next to the current risk signals
#
# Data sources (all free, no API key):
#   - USGS: every earthquake of the last 24 hours, updated each minute
#   - GDACS (UN / European Commission): earthquakes, cyclones, floods, volcanoes, droughts, wildfires,
#     each with an alert level (Green / Orange / Red)
#   - GDELT 2.0: events extracted by machine from world news, every 15 minutes
#   - RSS feeds (BBC, Al Jazeera, The Guardian): latest headlines
#   - GDELT DOC API: how much media attention a chokepoint (Hormuz, Suez...) gets

import html as htmllib  # decode &amp; and friends in page titles
import io  # treat downloaded bytes as a file
import re  # find the newest GDELT file name in a text
import time  # pauses, and RSS dates
import zipfile  # GDELT files come zipped
from concurrent.futures import ThreadPoolExecutor  # download many small files at the same time
from datetime import date, datetime, timedelta  # dates and time steps
from functools import lru_cache  # remember the result of a function for each input
from urllib.parse import urlparse  # split a web address into domain and path

import feedparser  # reads RSS news feeds
import pandas as pd  # tables of data
import plotly.express as px  # time-line and ranking charts
import pycountry  # country names <-> ISO codes
import pydeck as pdk  # interactive map with a real background (zoom, pan, click)
import requests  # downloads from the web
import streamlit as st  # the web-app framework

# Reuse the production data of the Supply Map to find out which countries matter for a commodity.
from commodity_map import CATALOG, _default_year, load_production

HEADERS = {"User-Agent": "Mozilla/5.0"}

# ---------------------------------------------------------------------------
# 0) CONSTANTS
# ---------------------------------------------------------------------------
ALERT_COLORS = {"Green": "#2ECC71", "Orange": "#F4A261", "Red": "#E63946"}  # GDACS scale: reserved for severity
ALERT_RANK = {"Green": 1, "Orange": 2, "Red": 3}
ALERT_ICONS = {"Red": "🔴", "Orange": "🟠", "Green": "🟢"}
HAZARDS = {"EQ": "Earthquake", "TC": "Tropical cyclone", "FL": "Flood", "VO": "Volcano", "DR": "Drought", "WF": "Wildfire"}
HAZARD_ICONS = {"Earthquake": "🌍", "Tropical cyclone": "🌀", "Flood": "🌊", "Volcano": "🌋", "Drought": "☀️", "Wildfire": "🔥"}
CONFLICT_COLORS = {
    "Armed violence": "#E63946",
    "Threats & force posture": "#F4A261",
    "Coercion & sanctions": "#9B5DE5",
    "Protests & unrest": "#5DADE2",
}
CONFLICT_ICONS = {"Armed violence": "💥", "Threats & force posture": "⚠️", "Coercion & sanctions": "⛔", "Protests & unrest": "✊"}
CONFLICT_PURPLE = "#9B5DE5"  # colour of conflict events on the Live map (natural events use the alert colours)
GDELT_CATEGORIES = {  # GDELT "CAMEO" root codes -> our four categories
    "18": "Armed violence", "19": "Armed violence", "20": "Armed violence",  # assault, fight, mass violence
    "13": "Threats & force posture", "15": "Threats & force posture",  # threaten, exhibit force
    "16": "Coercion & sanctions", "17": "Coercion & sanctions",  # reduce relations, coerce
    "14": "Protests & unrest",  # protest
}
# Places where a disruption moves commodity markets. Each has its real position and the words that identify it in an
# article address, because GDELT often puts such events at the wrong place (a strike at Hormuz can end up "in Iran",
# "in Washington" or "in New Delhi"). Descriptions are qualitative on purpose.
CHOKEPOINTS = {
    "Strait of Hormuz": dict(lat=26.57, lon=56.25, words="hormuz|persian gulf|gulf of oman", kw="hormuz", query='"Strait of Hormuz"',
                             also=("tankers?|vessels?|ships?|shipping|seafarers?|sailors?|maritime|mines?|mine laying|oil prices?", "iran|iranian|irgc|gulf"),
                             why="Crude oil, LNG, refined products"),
    "Red Sea / Bab el-Mandeb": dict(lat=13.5, lon=42.8, words="red sea|bab el mandeb|gulf of aden", kw="red sea",
                                    also=("tankers?|vessels?|ships?|shipping|seafarers?|maritime|container", "houthis?|yemen|yemeni"),
                                    query='("Red Sea" OR "Bab el-Mandeb")', why="Oil, LNG, grain, containers (Asia-Europe)"),
    "Suez Canal": dict(lat=30.6, lon=32.3, words="suez", kw="suez", query='"Suez Canal"', why="Oil, LNG, grain, containers (Asia-Europe)"),
    "Strait of Malacca": dict(lat=2.5, lon=101.5, words="malacca", kw="malacca", query='"Strait of Malacca"',
                              why="Crude oil, LNG, containers (Asia-Europe)"),
    "Black Sea / Turkish Straits": dict(lat=43.5, lon=33.5, words="black sea|bosphorus|bosporus|dardanelles", kw="black sea",
                                        query='("Black Sea" OR Bosphorus)', why="Wheat, corn, sunflower oil, Kazakh and Russian oil"),
    "Panama Canal": dict(lat=9.1, lon=-79.7, words="panama canal", kw="panama canal", query='"Panama Canal"',
                         why="LNG, US grain exports, containers"),
    "Taiwan Strait": dict(lat=24.5, lon=119.5, words="taiwan strait", kw="taiwan strait", query='"Taiwan Strait"',
                          why="Semiconductors, electronics, container shipping"),
    "South China Sea": dict(lat=14.0, lon=114.0, words="south china sea", kw="south china sea", query='"South China Sea"',
                            why="Container shipping, oil and LNG to East Asia"),
}
NAME_ALIASES = {  # names GDELT uses that pycountry does not recognise directly
    "Russia": "RUS", "Iran": "IRN", "Syria": "SYR", "South Korea": "KOR", "North Korea": "PRK",
    "Vietnam": "VNM", "Turkey": "TUR", "Bolivia": "BOL", "Venezuela": "VEN", "Tanzania": "TZA",
    "Laos": "LAO", "Moldova": "MDA", "Brunei": "BRN", "Czech Republic": "CZE", "Congo (Kinshasa)": "COD",
    "Congo (Brazzaville)": "COG", "Cote d'Ivoire": "CIV", "Burma": "MMR", "Taiwan": "TWN",
    "Palestinian Territory": "PSE", "Gaza Strip": "PSE", "West Bank": "PSE", "Kosovo": "XKX",
    "Bosnia-Herzegovina": "BIH", "Cote D'ivoire": "CIV", "Democratic Republic Of The Congo": "COD",
    "Swaziland": "SWZ", "Macedonia": "MKD", "Cape Verde": "CPV", "East Timor": "TLS",
}
NEWS_FEEDS = {  # world-news RSS feeds: free, no rate limit
    "BBC": "http://feeds.bbci.co.uk/news/world/rss.xml",
    "Al Jazeera": "https://www.aljazeera.com/xml/rss/all.xml",
    "The Guardian": "https://www.theguardian.com/world/rss",
}
RISK_WORDS = re.compile(
    r"\b(war|attack|strike|strikes|missile|drone|troops|military|conflict|ceasefire|sanction|sanctions|coup|"
    r"protest|protests|unrest|killed|clashes|invasion|blockade|earthquake|quake|hurricane|typhoon|cyclone|storm|"
    r"flood|floods|wildfire|volcano|eruption|drought|embargo|tariff|tariffs)\b",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# 1) SMALL HELPERS
# ---------------------------------------------------------------------------
@lru_cache(maxsize=None)
def name_to_iso3(name: str) -> str | None:
    """'Russia' -> 'RUS'. Returns None for names we cannot match (oceans, regions...)."""
    if name in NAME_ALIASES:
        return NAME_ALIASES[name]
    try:
        return pycountry.countries.lookup(name).alpha_3
    except LookupError:
        return None


def _rgba(hex_color: str, alpha: int = 200) -> list[int]:
    h = hex_color.lstrip("#")
    return [int(h[i : i + 2], 16) for i in (0, 2, 4)] + [alpha]


def _now() -> datetime:
    return datetime.utcnow()  # naive UTC time: every date in this file is UTC without a timezone


def _ago(moment) -> str:
    seconds = max(0, int((_now() - pd.Timestamp(moment).to_pydatetime()).total_seconds()))
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} d ago"


def _is_dark() -> bool:
    try:
        return st.context.theme.type != "light"
    except Exception:
        return True


def _chip(color: str, text: str, pulse: bool = False) -> str:
    # A coloured dot + a text label (never colour alone). The text keeps the normal text colour.
    dot_style = "animation:rmpulse 1.6s infinite;" if pulse else ""
    return (
        '<span style="display:inline-flex;align-items:center;gap:.45rem;padding:.3rem .8rem;margin:0 .5rem .5rem 0;'
        f'border-radius:999px;border:1px solid {color}66;background:{color}1f;font-size:.88rem;">'
        f'<span style="width:.6rem;height:.6rem;border-radius:50%;background:{color};display:inline-block;{dot_style}"></span>{text}</span>'
    )


PULSE_CSS = (
    "<style>@keyframes rmpulse{0%{box-shadow:0 0 0 0 rgba(46,204,113,.7)}"
    "70%{box-shadow:0 0 0 8px rgba(46,204,113,0)}100%{box-shadow:0 0 0 0 rgba(46,204,113,0)}}</style>"
)


def _kpis(metrics: list[tuple]) -> None:
    for col, (label, value, delta) in zip(st.columns(len(metrics)), metrics):
        col.metric(label, value, delta, delta_color="off")


# ---------------------------------------------------------------------------
# 2) NEWS, THE CLICKABLE MAP AND THE DETAIL CARD
# ---------------------------------------------------------------------------
@st.cache_data(ttl=300, show_spinner=False)
def load_news_pool() -> list[dict]:
    """Every current headline of the world-news RSS feeds, newest first."""
    items = []
    for source, url in NEWS_FEEDS.items():
        for entry in feedparser.parse(url).entries:
            if entry.get("published_parsed"):
                items.append(
                    {"source": source, "title": entry.get("title", ""), "link": entry.get("link", ""),
                     "time": datetime.utcfromtimestamp(time.mktime(entry["published_parsed"]))}
                )
    return sorted(items, key=lambda i: i["time"], reverse=True)


def load_headlines(limit: int = 15) -> list[dict]:
    """Latest world headlines that mention conflict, unrest, sanctions or disasters."""
    return [i for i in load_news_pool() if RISK_WORDS.search(i["title"])][:limit]


def _related_news(*keywords: str, limit: int = 5) -> list[dict]:
    words = [k.lower() for k in keywords if k and len(k) > 3]
    if not words:
        return []
    return [i for i in load_news_pool() if any(w in i["title"].lower() for w in words)][:limit]


BASE_ZOOM = 0.45  # the zoom at which the whole world fits in the map: bubbles have their normal size here


def _choke_layers(follow_zoom: bool = True, names: list[str] | None = None) -> list:
    """Rings and names for the chokepoints that have activity, drawn under the data bubbles. Not pickable."""
    rings = pd.DataFrame([{"name": n, "lat": i["lat"], "lon": i["lon"]} for n, i in CHOKEPOINTS.items() if names is None or n in names])
    if rings.empty:
        return []
    # "common" units follow the zoom (a size of 1 doubles each time you zoom in once); min/max keep the ring readable.
    size = dict(get_radius=24 / 2**BASE_ZOOM, radius_units="common", radius_min_pixels=12, radius_max_pixels=40) if follow_zoom \
        else dict(get_radius=24, radius_units="pixels")  # a bit bigger than the biggest bubble, so the ring stays visible
    return [
        pdk.Layer("ScatterplotLayer", data=rings, id="choke_rings", get_position=["lon", "lat"], filled=False, stroked=True,
                  get_line_color=[235, 235, 235, 200], line_width_min_pixels=2, pickable=False, **size),
        pdk.Layer("TextLayer", data=rings, id="choke_names", get_position=["lon", "lat"], get_text="name", get_size=12,
                  get_color=[235, 235, 235, 230], get_pixel_offset=[0, 34], pickable=False),
    ]


def _short_label(title: str) -> str:
    """'Armed violence · Moscow, Moskva, Russia' -> 'Moscow'. Earthquakes: 'M 4.5 · 45 km ESE of Al Hilla' -> 'M 4.5'."""
    title = str(title)
    label = title.split(" · ")[0] if title.startswith("M ") else title.split(" · ")[-1].split(", ")[0]
    return label if len(label) <= 24 else label[:23] + "…"


def _deck_map(df: pd.DataFrame, layer_id: str, key: str, height: int = 540, zoom: float = BASE_ZOOM, chokepoints: list[str] | None = None) -> dict | None:
    """Draw clickable points on a real map. `df` needs: lat, lon, radius (pixels at the starting zoom), color ([r, g, b, a]),
    title and subtitle (shown on hover). Returns the record of the clicked point, or None."""
    dark = _is_dark()
    follow = st.toggle(
        "Bubbles follow the zoom", value=True, key=f"{key}_follow",
        help="On: bubbles grow when you zoom in and shrink when you zoom out, and place names appear once you are zoomed in. "
        "Off: bubbles keep the same size on the screen.",
    )
    layers = _choke_layers(follow, chokepoints) if chokepoints else []  # a ring only where something is happening
    if follow:
        # Radius in "common" units: it scales with the map, like a real distance, but without the latitude distortion.
        # At the starting zoom the size is exactly the old pixel size; min/max stop bubbles from vanishing (3 px) or from
        # taking over the map (26 px) when you zoom in a lot.
        layer = pdk.Layer(
            "ScatterplotLayer", data=df.assign(radius_common=df["radius"] / 2**zoom), id=layer_id, get_position=["lon", "lat"],
            get_radius="radius_common", radius_units="common", radius_min_pixels=3, radius_max_pixels=26,
            get_fill_color="color", get_line_color=[0, 0, 0, 160] if dark else [255, 255, 255, 220],
            stroked=True, line_width_min_pixels=1, pickable=True, auto_highlight=True,
        )
        # Place names: their size also follows the zoom, so they are too small to see (and do not clutter) until you zoom in.
        names = df.sort_values("radius", ascending=False).head(80).assign(label=lambda x: x["title"].map(_short_label))[["lat", "lon", "label"]]
        label_layer = pdk.Layer(
            "TextLayer", data=names, id=f"{layer_id}_names", get_position=["lon", "lat"], get_text="label", get_size=1.1,
            size_units="common", size_min_pixels=0, size_max_pixels=15, get_color=[240, 240, 240, 235] if dark else [30, 30, 30, 235],
            get_pixel_offset=[0, 30], font_settings={"sdf": True}, outline_width=2, outline_color=[0, 0, 0, 220] if dark else [255, 255, 255, 230],
            pickable=False,
        )
        layers += [layer, label_layer]
    else:
        layers += [pdk.Layer(
            "ScatterplotLayer", data=df, id=layer_id, get_position=["lon", "lat"], get_radius="radius", radius_units="pixels",
            get_fill_color="color", get_line_color=[0, 0, 0, 160] if dark else [255, 255, 255, 220],
            stroked=True, line_width_min_pixels=1, pickable=True, auto_highlight=True,
        )]
    deck = pdk.Deck(
        layers=layers,
        initial_view_state=pdk.ViewState(latitude=28, longitude=12, zoom=zoom, pitch=0),
        map_provider="carto",
        map_style="dark" if dark else "light",
        tooltip={
            "html": "<b>{title}</b><br/>{subtitle}",
            "style": {"backgroundColor": "#15171c", "color": "#f3f4f6", "fontFamily": "sans-serif", "fontSize": "13px"},
        },
    )
    event = st.pydeck_chart(deck, height=height, on_select="rerun", selection_mode="single-object", key=key)
    try:
        picked = event.selection.objects.get(layer_id) or []
    except Exception:
        picked = []
    if not picked:
        return None
    rec = picked[0]
    signature = f"{rec.get('title')}|{rec.get('lat')}|{rec.get('lon')}"
    if st.session_state.get(f"_picked_{key}") != signature:  # tell the user the click was taken into account
        st.session_state[f"_picked_{key}"] = signature
        st.toast(f"Selected: {rec.get('title')}. Details are in the panel on the right.", icon="📍")
    return rec


def _detail_card(rec: dict | None, hint: str, articles: list[dict] | None = None) -> None:
    """The panel shown next to a map: what happened at the clicked point."""
    with st.container(border=True):
        if not rec:
            st.markdown("**Click a point on the map**")
            st.caption(hint)
            return
        st.markdown(f"##### {rec.get('icon', '')} {rec.get('title', '')}")
        level = rec.get("level")
        if level in ALERT_COLORS:
            st.markdown(_chip(ALERT_COLORS[level], f"{level} alert"), unsafe_allow_html=True)
        elif level:
            st.markdown(_chip(CONFLICT_COLORS.get(level, "#8A8F98"), level), unsafe_allow_html=True)
        for line in str(rec.get("detail", "")).split("\n"):
            if line.strip():
                st.markdown(line)
        if rec.get("link"):
            st.link_button(rec.get("link_label") or "Open source", rec["link"], width="stretch")
        if articles:
            st.markdown("**Articles about this place**")
            for a in articles:
                st.markdown(f"- [{a['title']}]({a['url']})  \n  <small>{a['meta']}</small>", unsafe_allow_html=True)
        news = _related_news(rec.get("country", ""), rec.get("keyword", ""))
        if news:
            st.markdown("**In the news**")
            for n in news:
                st.markdown(f"- [{n['title']}]({n['link']})  \n  <small>{n['source']} · {_ago(n['time'])}</small>", unsafe_allow_html=True)


MAP_COLUMNS = ["lat", "lon", "radius", "color", "title", "subtitle", "icon", "level", "detail", "link", "link_label", "country", "keyword"]


# ---------------------------------------------------------------------------
# 3) DATA: GDACS, USGS, GDELT
# ---------------------------------------------------------------------------
GDACS_URL = "https://www.gdacs.org/gdacsapi/api/events/geteventlist/SEARCH"


def _gdacs_fetch(alert_levels: str, start: datetime, end: datetime, max_pages: int) -> list[dict]:
    features = []
    for page in range(1, max_pages + 1):  # the API gives 100 events per page
        params = {
            "eventlist": "EQ;TC;FL;VO;DR;WF", "fromdate": f"{start:%Y-%m-%d}", "todate": f"{end:%Y-%m-%d}",
            "alertlevel": alert_levels, "pagesize": 100, "pagenumber": page,
        }
        # The GDACS server is sometimes overloaded. One short attempt only: when it fails, load_gdacs() stops
        # asking for two minutes (instead of making every page view wait).
        resp = requests.get(GDACS_URL, params=params, headers=HEADERS, timeout=8)
        resp.raise_for_status()
        page_features = resp.json().get("features", [])
        features += page_features
        if len(page_features) < 100:  # last page
            break
    return features


USGS_QUERY = "https://earthquake.usgs.gov/fdsnws/event/1/query"
EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events"
EONET_HAZARDS = {  # NASA EONET category -> (our hazard code, our hazard name)
    "wildfires": ("WF", "Wildfire"), "volcanoes": ("VO", "Volcano"), "severeStorms": ("TC", "Tropical cyclone"),
    "floods": ("FL", "Flood"), "drought": ("DR", "Drought"),
}


def _event_row(**kw) -> dict:
    """One natural event, with the same columns as the GDACS table (so the rest of the page does not care)."""
    row = {
        "event_id": "", "hazard_code": "", "hazard": "", "name": "", "country": "", "countries_full": "", "iso3": "", "iso3_all": [],
        "alert": "Green", "severity": "", "sev_value": None, "start": None, "end": None, "current": False, "lat": 0.0, "lon": 0.0, "report": "",
        "source": "GDACS",
    }
    row.update(kw)
    return row


@st.cache_data(ttl=600, show_spinner="Downloading earthquakes and events (USGS, NASA)...")
def _load_fallback() -> pd.DataFrame:
    """Used when GDACS is down: earthquakes M4.5+ of the last 90 days (USGS) and open events (NASA EONET)."""
    rows = []
    start = _now() - timedelta(days=90)
    resp = requests.get(
        USGS_QUERY,
        params={"format": "geojson", "starttime": f"{start:%Y-%m-%d}", "minmagnitude": 4.5, "orderby": "time", "limit": 2000},
        headers=HEADERS, timeout=30,
    )
    resp.raise_for_status()
    for f in resp.json()["features"]:
        p, (lon, lat, depth) = f["properties"], f["geometry"]["coordinates"]
        mag, moment = float(p["mag"]), datetime.utcfromtimestamp(p["time"] / 1000)
        # USGS PAGER alert when there is one, else a simple magnitude rule (6+ orange, 7+ red)
        alert = {"red": "Red", "orange": "Orange"}.get((p.get("alert") or "").lower()) or ("Red" if mag >= 7 else "Orange" if mag >= 6 else "Green")
        country = (p.get("place") or "").split(", ")[-1]
        iso3 = name_to_iso3(country) or ""
        rows.append(_event_row(
            event_id=f"usgs-{f['id']}", hazard_code="EQ", hazard="Earthquake", name=p.get("title", ""), country=country, countries_full=country,
            iso3=iso3, iso3_all=[iso3] if iso3 else [], alert=alert, severity=f"Magnitude {mag:.1f}, depth {depth:.0f} km", sev_value=mag,
            start=moment, end=moment, lat=lat, lon=lon, report=p.get("url", ""), source="USGS",
        ))
    # NASA EONET: two requests (the many wildfires would otherwise crowd out the rarer storms, floods and volcanoes)
    for categories, limit in (("severeStorms,volcanoes,floods,drought", 300), ("wildfires", 250)):
        try:
            r = requests.get(EONET_URL, params={"status": "all", "days": 60, "limit": limit, "category": categories}, headers=HEADERS, timeout=40)
            r.raise_for_status()
            events = r.json().get("events", [])
        except requests.RequestException:
            continue
        for e in events:
            code, hazard = EONET_HAZARDS.get(e["categories"][0]["id"], (None, None))
            points = [g for g in e.get("geometry", []) if g.get("type") == "Point"]
            if not code or not points:
                continue
            last = points[-1]
            wind = last.get("magnitudeValue") if last.get("magnitudeUnit") == "kts" else None
            alert = "Red" if wind and wind >= 100 else "Orange" if wind and wind >= 64 else "Green"  # hurricane-force wind = orange
            rows.append(_event_row(
                event_id=e["id"], hazard_code=code, hazard=hazard, name=e["title"], alert=alert,
                severity=(f"{last['magnitudeValue']:,.0f} {last.get('magnitudeUnit', '')}" if last.get("magnitudeValue") else ""),
                start=pd.to_datetime(points[0]["date"]).tz_localize(None), end=pd.to_datetime(e.get("closed") or last["date"]).tz_localize(None),
                current=e.get("closed") is None, lat=last["coordinates"][1], lon=last["coordinates"][0],
                report=(e.get("sources") or [{}])[0].get("url") or e.get("link", ""), source="NASA EONET",
            ))
    df = pd.DataFrame(rows).drop_duplicates("event_id")
    df["start"], df["end"] = pd.to_datetime(df["start"]), pd.to_datetime(df["end"])
    return df


@st.cache_resource
def _gdacs_state() -> dict:
    return {}  # remembers the last good download and the last failure, shared by every visitor


def gdacs_fallback_active() -> bool:
    """True when GDACS is unreachable and the natural events come from USGS and NASA EONET instead."""
    return bool(_gdacs_state().get("fallback")) and "last_good" not in _gdacs_state()


FALLBACK_NOTE = (
    "GDACS (the UN alert service) is unreachable right now. Showing earthquakes from USGS and events from NASA EONET instead. "
    "Earthquake colours follow the USGS alert or the magnitude; fires, floods and volcanoes have no alert level, so they are shown as green."
)


def gdacs_stale_since() -> datetime | None:
    """When the data we show was downloaded, if GDACS is unreachable and we show an older copy; otherwise None."""
    state = _gdacs_state()
    return state.get("loaded_at") if state.get("stale") else None


def load_gdacs() -> pd.DataFrame:
    """Disaster events of the last 90 days. If GDACS is down, returns the last good copy (see gdacs_stale_since)."""
    state = _gdacs_state()
    recently_failed = state.get("failed_at") and time.time() - state["failed_at"] < 900  # do not hammer a server that is down
    if not recently_failed:
        try:
            df = _load_gdacs_fresh()
            state.update(last_good=df, loaded_at=_now(), stale=False, fallback=False)
            state.pop("failed_at", None)
            return df
        except Exception:
            state["failed_at"] = time.time()
    if "last_good" in state:
        state["stale"] = True
        return state["last_good"]
    state["fallback"] = True  # GDACS has never answered since the app started: use USGS + NASA instead
    return _load_fallback()


@st.cache_data(ttl=300, show_spinner="Downloading GDACS disaster alerts...")
def _load_gdacs_fresh() -> pd.DataFrame:
    """Disaster events of the last 90 days: one row per event."""
    end = _now() + timedelta(days=1)
    start = end - timedelta(days=91)
    # Two requests so that the rarer Orange/Red alerts are never crowded out by the many Green ones.
    features = _gdacs_fetch("Orange;Red", start, end, 3) + _gdacs_fetch("Green", start, end, 4)
    rows = []
    for f in features:
        p, (lon, lat) = f["properties"], f["geometry"]["coordinates"][:2]
        sev = p.get("severitydata") or {}
        affected = p.get("affectedcountries") or []
        names = [c.get("countryname", "") for c in affected if c.get("countryname")]
        rows.append(
            {
                "event_id": p["eventid"],
                "hazard_code": p["eventtype"],
                "hazard": HAZARDS.get(p["eventtype"], p["eventtype"]),
                "name": p.get("name", ""),
                # One country: its name. Several (droughts, floods): "Burundi +12 more".
                "country": (names[0] + (f" +{len(names) - 1} more" if len(names) > 1 else "")) if names else (p.get("country") or ""),
                "countries_full": ", ".join(names) or (p.get("country") or ""),
                "iso3": p.get("iso3") or "",
                "iso3_all": [c["iso3"] for c in affected if c.get("iso3")] or ([p["iso3"]] if p.get("iso3") else []),
                "alert": p.get("alertlevel", "Green"),
                "severity": sev.get("severitytext", ""),
                "sev_value": sev.get("severity") if isinstance(sev.get("severity"), (int, float)) else None,
                "start": pd.to_datetime(p.get("fromdate")),
                "end": pd.to_datetime(p.get("todate")),
                "current": str(p.get("iscurrent", "")).lower() == "true",
                "lat": lat,
                "lon": lon,
                "report": (p.get("url") or {}).get("report", ""),
                "source": "GDACS",
            }
        )
    df = pd.DataFrame(rows).drop_duplicates(["event_id", "hazard_code"])
    now = pd.Timestamp(_now())
    recent = df["end"] >= now - pd.Timedelta(days=90)
    ongoing = df["current"] & (df["start"] >= now - pd.Timedelta(days=180))  # long droughts, but not stale entries
    return df[recent | ongoing]


@st.cache_data(ttl=60, show_spinner=False)
def load_usgs() -> pd.DataFrame:
    """Every earthquake of magnitude 2.5+ of the last 24 hours (USGS updates this feed every minute)."""
    resp = requests.get("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson", headers=HEADERS, timeout=30)
    resp.raise_for_status()
    rows = []
    for f in resp.json()["features"]:
        p, (lon, lat, depth) = f["properties"], f["geometry"]["coordinates"]
        if p.get("mag") is None:
            continue
        rows.append(
            {
                "mag": float(p["mag"]), "place": p.get("place") or "", "time": datetime.utcfromtimestamp(p["time"] / 1000),
                "depth": depth, "tsunami": bool(p.get("tsunami")), "felt": p.get("felt") or 0, "link": p.get("url", ""),
                "lat": lat, "lon": lon,
            }
        )
    return pd.DataFrame(rows)


# GDELT reads thousands of articles with software, and it often misreads them: a film review "fights", a comic shop
# "kills" a price. The web address of the article tells a lot, so we score it with word lists.
def _wordlist(words: str) -> re.Pattern:
    return re.compile(r"\b(?:" + words + r")\b", re.IGNORECASE)


_ENTERTAINMENT_WORDS = (
    "movies?|films?|trailers?|comics?|comicbook|marvel|batman|superman|star wars|god of war|netflix|box office|episodes?|anime|manga|gaming|"
    "video games?|celebrit(?:y|ies)|albums?|concerts?|recipes?|horoscopes?|fashion|entertainment|sports?|football|soccer|nfl|nba|mlb|"
    "nhl|cricket|ipl|wrestling|ufc|boxing|rugby|tennis|golf|formula 1|streaming|toys?|lego|cosplay|lifestyle|travel|dating|beauty|"
    "ebay|amazon|etsy|shopping|coupons?|gifts?|tv|playoffs?|peaky blinders|whats on|horror|thriller|sitcom|reality show|podcast|"
    "obituar(?:y|ies)|weather|forecast|release date|delayed?|postponed|cast|actor|actress|director|singer|album|"
    "press releases?|newsfile|business wire|businesswire|prnewswire|globenewswire|accesswire|stakes?"  # company press releases
)
# Stems that must be caught INSIDE a compound word of an address: "movienews", "filmibeat", "tollywood", "showbiz"...
_ENTERTAINMENT_STEMS = (
    "movie|film|cinema|bollywood|tollywood|kollywood|mollywood|hollywood|celeb|gossip|trailer|teaser|showbiz|entertain|lifestyle|"
    "boxoffice|webseries|netflix|tvshow|fashion|sportsnews|esports|gaming|gamer|videogame|anime|manga|cosplay|kpop|horoscope|astrology|"
    "recipe|serial|ottplatform|musicvideo"
)
# Sites that are about cinema, games, celebrities or sport (the address text is "domain path" with symbols replaced by spaces).
_ENTERTAINMENT_SITES = (
    "gulte|filmibeat|pinkvilla|bollywoodhungama|123telugu|greatandhra|idlebrain|cinejosh|tollywood|ign com|gamespot|polygon|kotaku|"
    "screenrant|collider|deadline com|variety com|hollywoodreporter|rottentomatoes|imdb|ew com|tmz|etonline|billboard|rollingstone|"
    "espn|cricbuzz|goal com|sportskeeda|bleacherreport|filmcompanion|koimoi|bollywoodlife|zoomtventertainment|indianexpress entertainment"
)
ENTERTAINMENT = re.compile(
    r"\b(?:" + _ENTERTAINMENT_WORDS + r")\b|(?:" + _ENTERTAINMENT_STEMS + r")|\b(?:" + _ENTERTAINMENT_SITES + r")\b", re.IGNORECASE
)
LOCAL_CRIME = _wordlist(
    "murder(?:ed|er)?|stabb(?:ing|ed)|robbery|burglary|theft|shoplifting|sentenced|jury|probation|bail|charged|"
    "crash(?:ed|es|ing)?|collision|accident|vehicles?|hippo|wildlife|animals?|dog|bear|shark|crocodile|"  # accidents and animal stories
    "shootings?|suspects?|police|sheriff|arrest(?:ed|s)?|injured|mcdonalds?|school|teacher|student|home invasion|break in"  # local crime
)
# A STRONG word is almost always about conflict or geopolitics on its own. A WEAK word is ambiguous ("God of War" is a video game,
# "strike rate" is cricket, "attack on titan" is an anime), so an article needs two weak words to count.
STRONG_WORDS = _wordlist(
    "missiles?|airstrikes?|air strikes?|drone strikes?|drone attacks?|troops|soldiers?|military|army|navy|warships?|ceasefire|truce|"
    "militants?|militias?|insurgents?|terror(?:ist|ists|ism)?|gunmen|shelling|coup|sanctions?|embargo|blockade|"
    "war crimes|hamas|hezbollah|houthis?|gaza|israel|israeli|ukraine|ukrainian|russia|russian|kyiv|moscow|kremlin|tehran|iran|iranian|"
    "irgc|syria|syrian|yemen|sudan|somalia|taliban|afghanistan|kashmir|taiwan|nato|idf|pentagon|settlers|west bank|zelensky|"
    "zelenskyy|putin|netanyahu|pyongyang|north korea|kim jong|hormuz|red sea|bab el mandeb|persian gulf"
)
WEAK_WORDS = _wordlist(
    "wars?|warfare|attack(?:s|ed|ing)?|strikes?|drones?|killed|kills|dead|deaths?|bomb(?:s|ing|ings)?|blast|explosions?|clash(?:es)?|"
    "unrest|protest(?:s|ers)?|riots?|tariffs?|border|occupation|annex(?:ation)?|nuclear|ambassador|embassy|peace talks|congo|sahel|mali|"
    "hostages?|rebels?|invasion|lebanon|"  # ambiguous: "held hostage", Ole Miss Rebels, "home invasion", Lebanon County
    "niger|ethiopia|myanmar|haiti|libya|venezuela|cuba"
)
POLITICS_WORDS = _wordlist(
    "government|minister|president|parliament|elections?|crisis|talks|summit|trump|china|chinese|beijing|diplomat(?:s|ic)?|treaty|trade war"
)
RELEVANCE_MODES = ["Strict", "Loose", "Off"]


def _url_text(url: str) -> str:
    parsed = urlparse(url or "")
    return re.sub(r"[^a-z0-9]+", " ", f"{parsed.netloc} {parsed.path}".lower())


def apply_relevance(df: pd.DataFrame, mode: str) -> pd.DataFrame:
    """Keep the events whose article looks like real conflict / political news.
    Strict: one strong conflict word or two weak ones, no entertainment, no local crime. Loose: any conflict word, or general politics.
    Off: everything."""
    if mode == "Off" or df.empty:
        return df
    if mode == "Loose":
        return df[~df["entertainment"] & ((df["strong_hits"] + df["weak_hits"] > 0) | df["politics_words"])]
    # Local-crime words only count against an article that has no strong geopolitical word ("police fire tear gas at protesters in
    # Tehran" stays; "3 killed in a shooting, suspect found dead" goes).
    return df[~df["entertainment"] & ((df["strong_hits"] >= 1) | ((df["weak_hits"] >= 2) & ~df["local_crime"]))]


@st.cache_resource
def _title_store() -> dict:
    return {}


def _page_title(url: str, store: dict) -> str | None:
    """The real headline of an article (its <title>), or None if the site does not answer."""
    if url in store:
        return store[url]
    title = None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=4, stream=True)
        page = next(resp.iter_content(65536), b"").decode(resp.encoding or "utf-8", errors="ignore")  # first 64 KB are enough
        patterns = (
            r'<meta[^>]*(?:property|name)=["\']og:title["\'][^>]*content=["\']([^"\']+)',
            r'<meta[^>]*content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']og:title["\']',
            r"<title[^>]*>([^<]{5,250})</title>",
        )
        for pattern in patterns:
            found = re.search(pattern, page, re.IGNORECASE | re.DOTALL)
            if found:
                title = " ".join(htmllib.unescape(found.group(1)).split())
                break
    except Exception:
        pass
    store[url] = title
    return title


def page_titles(urls: list[str]) -> list[str | None]:
    store = _title_store()
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(lambda u: _page_title(u, store), urls))


# Countries named in an article's address. If the address names one and GDELT put the event somewhere else (typically the reporting outlet's
# country, like "Iranian drone kills soldiers in Kuwait" geocoded in the US), the event is moved to the named country.
OUTLET_COUNTRIES = ["United States", "United Kingdom", "Canada", "Australia", "New Zealand", "Ireland"]  # where outlets sit, not where things happen
COUNTRY_SPOTS = {  # name: (words found in the address, latitude, longitude)
    "Kuwait": ("kuwait|kuwaiti", 29.3, 47.5), "Iran": ("iran|iranian|tehran", 32.4, 53.7), "Iraq": ("iraq|iraqi|baghdad", 33.2, 43.7),
    "Israel": ("israel|israeli|tel aviv|jerusalem", 31.0, 34.9), "Gaza": ("gaza|rafah|khan younis", 31.4, 34.3),
    "Lebanon": ("lebanese|beirut|hezbollah", 33.9, 35.9), "Syria": ("syria|syrian|damascus", 34.8, 38.9), "Yemen": ("yemen|yemeni|houthis?|sanaa", 15.6, 48.5),
    "Saudi Arabia": ("saudi|riyadh", 24.0, 45.0), "Qatar": ("qatar|qatari|doha", 25.3, 51.2), "United Arab Emirates": ("emirates|emirati|abu dhabi|dubai", 24.3, 54.4),
    "Bahrain": ("bahrain|bahraini", 26.0, 50.55), "Oman": ("oman|omani|muscat", 21.5, 55.9), "Jordan": ("jordanian|amman", 31.2, 36.5),
    "Ukraine": ("ukraine|ukrainian|kyiv|kiev|kharkiv|odesa|zaporizhzhia", 49.0, 32.0), "Russia": ("russia|russian|moscow|kremlin", 56.0, 38.0),
    "Afghanistan": ("afghanistan|afghan|kabul|taliban", 33.9, 66.0), "Pakistan": ("pakistan|pakistani|islamabad|karachi", 30.4, 69.3),
    "India": ("indian army|kashmir|new delhi", 28.6, 77.2), "China": ("china|chinese|beijing", 35.0, 103.0), "Taiwan": ("taiwan|taiwanese|taipei", 23.7, 121.0),
    "North Korea": ("north korea|pyongyang", 40.0, 127.0), "South Korea": ("south korea|seoul", 36.5, 127.9),
    "Sudan": ("sudan|sudanese|khartoum|darfur", 15.5, 30.0), "Somalia": ("somalia|somali|mogadishu", 5.2, 46.2), "Libya": ("libya|libyan|tripoli", 27.0, 17.0),
    "Mali": ("mali|malian|bamako", 17.6, -4.0), "Ethiopia": ("ethiopia|ethiopian|tigray", 9.1, 40.5), "Myanmar": ("myanmar|burma", 21.9, 95.9),
    "Venezuela": ("venezuela|venezuelan|caracas", 7.0, -66.0), "Haiti": ("haiti|haitian", 19.0, -72.3), "Congo": ("congo|congolese|goma", -2.9, 23.7),
}
for _name, (_words, _la, _lo) in COUNTRY_SPOTS.items():
    COUNTRY_SPOTS[_name] = (re.compile(r"\b(?:" + _words + r")\b"), _la, _lo)


GDELT_COLUMNS = {  # position in the GDELT 2.0 events file -> name we use
    28: "root", 30: "goldstein", 31: "mentions", 33: "articles", 34: "tone", 52: "place", 56: "lat", 57: "lon", 59: "added", 60: "url",
}


@st.cache_resource
def _gdelt_store() -> dict:
    return {}  # one entry per 15-minute file: old files never change, so we download each one only once


@st.cache_data(ttl=120, show_spinner=False)
def _gdelt_latest_stamp() -> datetime:
    text = requests.get("http://data.gdeltproject.org/gdeltv2/lastupdate.txt", headers=HEADERS, timeout=20).text
    return datetime.strptime(re.search(r"gdeltv2/(\d{14})\.export", text).group(1), "%Y%m%d%H%M%S")


def _gdelt_file(stamp: datetime, store: dict) -> pd.DataFrame | None:
    key = f"v6:{stamp:%Y%m%d%H%M%S}"  # "v6": files cached by an older version of this code are ignored
    if key in store:
        return store[key]
    try:
        resp = requests.get(f"http://data.gdeltproject.org/gdeltv2/{stamp:%Y%m%d%H%M%S}.export.CSV.zip", headers=HEADERS, timeout=30)
        if resp.status_code != 200:
            return None
        with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
            df = pd.read_csv(zf.open(zf.namelist()[0]), sep="\t", header=None, dtype=str, usecols=list(GDELT_COLUMNS), quoting=3, on_bad_lines="skip")
    except Exception:
        return None
    df = df.rename(columns=GDELT_COLUMNS)
    df = df[df["root"].isin(GDELT_CATEGORIES)].copy()
    for col in ["mentions", "articles", "tone", "goldstein", "lat", "lon"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["lat", "lon", "place"])
    df = df[df["articles"] >= 2]  # an event reported by a single article is mostly noise
    df["category"] = df["root"].map(GDELT_CATEGORIES)
    df["country"] = df["place"].str.split(", ").str[-1]  # "Kyiv, Kyiv, Ukraine" -> "Ukraine"
    df["iso3"] = df["country"].map(name_to_iso3)
    df["added"] = pd.to_datetime(df["added"], format="%Y%m%d%H%M%S", errors="coerce").fillna(pd.Timestamp(stamp))
    text = df["url"].fillna("").map(_url_text)  # score the article from its web address
    df["entertainment"] = text.str.contains(ENTERTAINMENT)
    df["local_crime"] = text.str.contains(LOCAL_CRIME)
    df["strong_hits"] = text.str.count(STRONG_WORDS)  # how many strong / weak conflict words the address contains
    df["weak_hits"] = text.str.count(WEAK_WORDS)
    df["politics_words"] = text.str.contains(POLITICS_WORDS)
    # Put an event about a strait or canal ON that strait or canal, whatever place GDELT guessed.
    df["choke"] = None
    df["moved"] = False
    for name, info in CHOKEPOINTS.items():
        hit = text.str.contains(_wordlist(info["words"]))
        if "also" in info:  # second rule: a shipping word AND a regional actor, even if the strait is not named
            hit |= text.str.contains(_wordlist(info["also"][0])) & text.str.contains(_wordlist(info["also"][1]))
        hit &= df["choke"].isna()
        df.loc[hit, ["choke", "place", "country", "lat", "lon"]] = [name, name, name, info["lat"], info["lon"]]
    named = {n: text.str.contains(spot[0]) for n, spot in COUNTRY_SPOTS.items()}  # which countries each address names
    GAZA_GROUP = {"Israel", "Gaza", "West Bank", "Palestine", "Palestinian Territory"}  # GDELT's own names for the same theatre
    already_right = df["country"].isin(GAZA_GROUP) & (named["Israel"] | named["Gaza"])
    for n, mask in named.items():
        already_right |= mask & (df["country"] == n)  # the event already sits in a country the article names: leave it
    for n, (_, la, lo) in COUNTRY_SPOTS.items():  # otherwise move it to the first named country
        wrong = df["choke"].isna() & ~df["moved"] & ~already_right & named[n] & df["country"].isin(OUTLET_COUNTRIES)
        df.loc[wrong, ["place", "country", "lat", "lon", "moved"]] = [n, n, la, lo, True]
    df["iso3"] = df["country"].map(name_to_iso3).where(df["choke"].isna(), None)
    store[key] = df
    for old in sorted(store)[:-400]:  # keep roughly the last 4 days
        store.pop(old, None)
    return df


def load_gdelt_events(hours: int) -> pd.DataFrame:
    """Conflict / unrest events of the last `hours` hours (one file every 15 minutes)."""
    store = _gdelt_store()
    latest = _gdelt_latest_stamp()
    stamps = [latest - timedelta(minutes=15 * i) for i in range(hours * 4)]
    with st.spinner("Downloading GDELT events..."):
        with ThreadPoolExecutor(max_workers=8) as pool:  # many small downloads, done 8 at a time
            frames = [f for f in pool.map(lambda s: _gdelt_file(s, store), stamps) if f is not None]
    if not frames:
        raise ValueError("GDELT files not reachable")
    return pd.concat(frames, ignore_index=True)


def _slug_title(url: str) -> str:
    """'https://site.com/2026/12/01/army-strikes-border-town' -> 'army strikes border town (site.com)'."""
    parsed = urlparse(url)
    last = [p for p in parsed.path.split("/") if p][-1:] or [""]
    words = re.sub(r"\.(html?|php|aspx?)$", "", last[0]).replace("-", " ").replace("_", " ")
    words = re.sub(r"^\d+\.", "", words)  # leading article number, like "26778372."
    words = " ".join(w for w in words.split() if not w.isdigit()).strip()  # numeric ids inside the title
    domain = parsed.netloc.replace("www.", "")
    return (f"{words[:90]} ({domain})" if len(words) > 12 else domain) or url


# ---------------------------------------------------------------------------
# 4) A TIME-LINE WITH THE SELECTED WINDOW HIGHLIGHTED
# ---------------------------------------------------------------------------
def _timeline(df: pd.DataFrame, time_col: str, freq: str, group_col: str, colors: dict, window: tuple, height: int = 150) -> None:
    counts = df.assign(bucket=df[time_col].dt.floor(freq)).groupby(["bucket", group_col]).size().reset_index(name="events")
    fig = px.bar(counts, x="bucket", y="events", color=group_col, color_discrete_map=colors)
    fmt = "%Y-%m-%d %H:%M:%S"
    fig.add_vrect(
        x0=pd.Timestamp(window[0]).strftime(fmt), x1=pd.Timestamp(window[1]).strftime(fmt),
        fillcolor="rgba(230,57,70,0.10)", line_width=1, line_color="rgba(230,57,70,0.6)",
    )
    fig.update_layout(
        height=height, margin=dict(l=0, r=0, t=6, b=0), showlegend=False, xaxis_title=None, yaxis_title="events", bargap=0.15,
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    )
    fig.update_yaxes(showgrid=True, gridcolor="rgba(128,128,128,0.15)")
    st.plotly_chart(fig, width="stretch")


# ---------------------------------------------------------------------------
# 5) VIEW 1: LIVE
# ---------------------------------------------------------------------------
def _live_events(min_mag: float) -> pd.DataFrame:
    """Everything that happened in the last 24 hours, in one table with the same columns."""
    rows, notes = [], []
    try:  # earthquakes: colour by magnitude (6+ red, 5+ orange, else green)
        for q in load_usgs().query("mag >= @min_mag").itertuples():
            level = "Red" if q.mag >= 6 else "Orange" if q.mag >= 5 else "Green"
            rows.append(
                {
                    "when": q.time, "kind": "Earthquake", "icon": "🌍", "title": f"M {q.mag:.1f} · {q.place}", "level": level, "lat": q.lat, "lon": q.lon,
                    "radius": 3.5 + 1.8 * max(0.0, q.mag - 3), "color": _rgba(ALERT_COLORS[level], 210 if level != "Green" else 150),
                    "detail": f"**Magnitude {q.mag:.1f}**, depth {q.depth:.0f} km  \n{q.time:%d %b %Y %H:%M} UTC"
                    + ("  \n⚠️ Tsunami warning flag set" if q.tsunami else "") + (f"  \nReported felt by {int(q.felt)} people" if q.felt else ""),
                    "link": q.link, "link_label": "Open USGS event page", "country": "", "keyword": q.place.split(", ")[-1],
                }
            )
    except Exception:
        notes.append("Earthquakes (USGS) are temporarily unreachable.")
    try:  # GDACS alerts that are current or less than a day old, Orange and Red only (Green quakes are already above)
        g = load_gdacs()
        g = g[(g["alert"] != "Green") & ((g["end"] >= pd.Timestamp(_now()) - pd.Timedelta(hours=24)) | g["current"])]
        if gdacs_fallback_active():
            g = g[g["hazard_code"] != "EQ"]  # earthquakes already come from the USGS feed above
        for e in g.itertuples():
            rows.append(
                {
                    "when": e.end, "kind": e.hazard, "icon": HAZARD_ICONS.get(e.hazard, "⚠️"), "title": f"{e.hazard} · {e.country or e.name}",
                    "level": e.alert, "lat": e.lat, "lon": e.lon, "radius": {"Orange": 8, "Red": 12}.get(e.alert, 5), "color": _rgba(ALERT_COLORS[e.alert], 230),
                    "detail": f"{e.severity}  \nStarted {e.start:%d %b %Y}" + ("  \nOngoing" if e.current else ""),
                    "link": e.report, "link_label": f"Open {e.source} page", "country": e.country.split(" +")[0], "keyword": "",
                }
            )
    except Exception:
        notes.append("Disaster alerts are temporarily unreachable (GDACS, USGS and NASA).")
    try:  # chokepoints: their news comes in waves, so we look at the last 24 hours and any kind of conflict event
        day_ev = apply_relevance(load_gdelt_events(24), "Strict")
        for name, g in day_ev[day_ev["choke"].notna()].groupby("choke"):
            if g["mentions"].sum() < 8:
                continue
            top = g.sort_values("mentions", ascending=False).iloc[0]
            kinds = g.groupby("category")["mentions"].sum().sort_values(ascending=False)
            rows.append(
                {
                    "when": g["added"].max(), "kind": "Chokepoint", "icon": "🚢", "title": name, "level": kinds.index[0],
                    "lat": CHOKEPOINTS[name]["lat"], "lon": CHOKEPOINTS[name]["lon"],
                    "radius": 5 + min(14, 1.0 * float(g["mentions"].sum()) ** 0.5), "color": _rgba(CONFLICT_PURPLE, 210),
                    "detail": f"{len(g)} events, {int(g['mentions'].sum())} mentions in the last 24 hours  \n"
                    + ", ".join(f"{c.lower()}: {int(m)}" for c, m in kinds.items()) + f"  \n**Why it matters:** {CHOKEPOINTS[name]['why']}",
                    "link": top["url"], "link_label": "Open top article", "country": "", "keyword": CHOKEPOINTS[name]["kw"],
                }
            )
    except Exception:
        pass
    try:  # armed-violence events of the last hour, one bubble per place
        ev = apply_relevance(load_gdelt_events(1), "Strict")
        ev = ev[(ev["category"] == "Armed violence") & ev["choke"].isna()]  # chokepoints are handled above
        for place, g in ev.groupby("place"):
            if g["mentions"].sum() < 8:  # the threshold applies to the whole place, not to each small event
                continue
            top = g.sort_values("mentions", ascending=False).iloc[0]
            rows.append(
                {
                    "when": g["added"].max(), "kind": "Armed violence", "icon": "💥", "title": f"Armed violence · {place}", "level": "Armed violence",
                    "lat": float(g["lat"].mean()), "lon": float(g["lon"].mean()), "radius": 4 + min(11, 0.9 * float(g["mentions"].sum()) ** 0.5),
                    "color": _rgba(CONFLICT_PURPLE, 200),
                    "detail": f"{len(g)} event(s), {int(g['mentions'].sum())} mentions in the last hour",
                    "link": top["url"], "link_label": "Open top article", "country": top["country"], "keyword": place.split(", ")[0],
                }
            )
    except Exception:
        pass
    if gdacs_fallback_active():
        notes.append(FALLBACK_NOTE)
    stale = gdacs_stale_since()
    if stale:
        notes.append(f"GDACS is unreachable: disaster alerts are from {stale:%H:%M} UTC.")
    df = pd.DataFrame(rows)
    df.attrs["notes"] = notes
    if df.empty:
        return df
    df["when"] = pd.to_datetime(df["when"])
    df["subtitle"] = df.apply(lambda r: f"{r['kind']} · {_ago(r['when'])}", axis=1)
    return df.sort_values("when")


def _live_body() -> None:
    st.markdown(PULSE_CSS + _chip("#2ECC71", "LIVE", pulse=True) + _chip("#8A8F98", f"Updated {_now():%H:%M:%S} UTC"), unsafe_allow_html=True)
    c1, _ = st.columns([1, 3])
    min_mag = c1.slider("Minimum earthquake magnitude", 2.5, 6.0, 4.0, 0.5, key="rm_live_mag")
    events = _live_events(min_mag)
    for note in events.attrs.get("notes", []):
        st.warning(note)
    if events.empty:
        st.info("No event to show right now.")
        return
    day = events[events["when"] >= pd.Timestamp(_now()) - pd.Timedelta(hours=24)]
    disasters = day[~day["kind"].isin(["Earthquake", "Armed violence"]) & day["level"].isin(["Orange", "Red"])]
    _kpis(
        [
            ("Earthquakes, 24 h", f"{int((day['kind'] == 'Earthquake').sum())}", f"M{min_mag:.1f}+"),
            ("Disaster alerts (orange / red)", f"{len(disasters)}", "cyclones, floods, droughts..."),
            ("Armed-violence places, 1 h", f"{int((day['kind'] == 'Armed violence').sum())}", f"+ {int((day['kind'] == 'Chokepoint').sum())} chokepoints (24 h)"),
            ("Newest event", _ago(day["when"].max()) if len(day) else "n/a", None),
        ]
    )
    st.markdown(
        _chip(ALERT_COLORS["Green"], "natural, low") + _chip(ALERT_COLORS["Orange"], "natural, orange")
        + _chip(ALERT_COLORS["Red"], "natural, red") + _chip(CONFLICT_PURPLE, "conflict (white ring = chokepoint, last 24 h)"),
        unsafe_allow_html=True,
    )
    map_col, feed_col = st.columns([3, 1.7])
    with map_col:
        active = events.loc[events["kind"] == "Chokepoint", "title"].tolist()  # rings only where there is news
        clicked = _deck_map(events.assign(when=events["when"].dt.strftime("%Y-%m-%d %H:%M UTC"))[MAP_COLUMNS], "live", "rm_live_map", height=500, chokepoints=active)
    with feed_col:
        _detail_card(clicked, "Earthquakes, disaster alerts and armed-violence hotspots of the last 24 hours. Click one to see what happened.")
        st.markdown("**Latest, newest first**")
        with st.container(height=360 if clicked else 300, border=True):
            items = [(r.when, f"{r.icon} {r.title}", r.link) for r in events.itertuples()]
            items += [(h["time"], f"📰 {h['title']} — {h['source']}", h["link"]) for h in load_headlines(10)]
            for moment, text, link in sorted(items, key=lambda i: i[0], reverse=True)[:30]:
                st.markdown(f"[{text}]({link})  \n<small>{_ago(moment)}</small>", unsafe_allow_html=True)


def render_live() -> None:
    auto = st.toggle("Auto-refresh every 60 seconds", value=True, key="rm_auto")
    # A fragment re-runs only this block (not the whole page). run_every=None turns the refresh off.
    st.fragment(_live_body, run_every=60 if auto else None)()


# ---------------------------------------------------------------------------
# 6) VIEW 2: NATURAL DISASTERS
# ---------------------------------------------------------------------------
def render_natural() -> None:
    try:
        df = load_gdacs()
    except Exception as exc:
        st.error(f"Could not load GDACS alerts: {exc}")
        return
    if gdacs_stale_since():
        st.warning(f"GDACS is unreachable right now: showing the copy downloaded at {gdacs_stale_since():%H:%M} UTC.")
    elif gdacs_fallback_active():
        st.info(FALLBACK_NOTE)

    today = date.today()
    st.markdown("**Time window**")
    start_day, end_day = st.slider(
        "Time window", min_value=today - timedelta(days=90), max_value=today, value=(today - timedelta(days=14), today),
        format="MMM D", key="rm_nat_range", label_visibility="collapsed",
    )
    window = (pd.Timestamp(start_day), pd.Timestamp(end_day) + pd.Timedelta(days=1))
    c2, c3 = st.columns([3, 2])
    hazards = c2.multiselect("Hazards", list(HAZARDS.values()), default=list(HAZARDS.values()), key="rm_hazards")
    level = c3.segmented_control("Alert level", ["All", "Orange+", "Red"], default="All", required=True, key="rm_level")

    base = df[df["hazard"].isin(hazards) & (df["alert"].map(ALERT_RANK) >= {"All": 1, "Orange+": 2, "Red": 3}[level])]
    if len(base):
        _timeline(base, "start", "D", "alert", ALERT_COLORS, window)
    view = base[(base["start"] < window[1]) & (base["end"] >= window[0])]  # events active during the window
    if view.empty:
        st.info("No event matches these filters.")
        return

    quakes = view[view["hazard_code"] == "EQ"]
    _kpis(
        [
            ("Events", f"{len(view)}", f"{view['country'].nunique()} countries"),
            ("Orange / Red alerts", f"{int((view['alert'] != 'Green').sum())}", f"{int((view['alert'] == 'Red').sum())} red"),
            ("Wildfires", f"{int((view['hazard_code'] == 'WF').sum())}", None),
            ("Strongest earthquake", f"M {quakes['sev_value'].max():.1f}" if len(quakes) and quakes["sev_value"].notna().any() else "n/a", None),
        ]
    )

    pts = view.sort_values("alert", key=lambda s: s.map(ALERT_RANK)).copy()  # green first, red last: red is drawn on top
    pts["radius"] = [
        (3.5 + 1.8 * max(0.0, r.sev_value - 3) if r.hazard_code == "EQ" and pd.notna(r.sev_value) else {"Green": 4, "Orange": 8, "Red": 12}[r.alert])
        for r in pts.itertuples()
    ]
    pts["color"] = pts["alert"].map(lambda a: _rgba(ALERT_COLORS[a], {"Green": 150, "Orange": 215, "Red": 235}[a]))
    pts["icon"] = pts["hazard"].map(HAZARD_ICONS)
    pts["title"] = pts["hazard"] + " · " + pts["country"].where(pts["country"] != "", pts["name"])
    pts["subtitle"] = pts["alert"] + " alert · " + pts["start"].dt.strftime("%d %b %Y")
    pts["level"] = pts["alert"]
    pts["detail"] = (
        pts["severity"] + "  \n" + pts["start"].dt.strftime("%d %b %Y") + " → " + pts["end"].dt.strftime("%d %b %Y")
        + pts["current"].map({True: "  \nOngoing", False: ""}) + "  \n**Affected:** " + pts["countries_full"].str.slice(0, 180)
    )
    pts["link"], pts["link_label"], pts["keyword"] = pts["report"], "Open " + pts["source"] + " page", ""
    pts["country"] = pts["country"].str.replace(r" \+\d+ more$", "", regex=True)

    st.markdown(
        "".join(_chip(ALERT_COLORS[a], f"{a} alert") for a in ["Green", "Orange", "Red"]) + "<small>Bigger point = stronger event (earthquakes: by magnitude).</small>",
        unsafe_allow_html=True,
    )
    map_col, detail_col = st.columns([3, 1.6])
    with map_col:
        clicked = _deck_map(pts[MAP_COLUMNS], "natural", "rm_nat_map")
    with detail_col:
        _detail_card(clicked, "Each point is a natural event (earthquake, fire, storm, flood...). Click one for its details, the source page and related news.")

    st.markdown("**All events in this window**")
    table = view.sort_values(["alert", "start"], key=lambda s: s.map(ALERT_RANK) if s.name == "alert" else s, ascending=[False, False])
    st.dataframe(
        table.assign(Date=table["start"].dt.strftime("%Y-%m-%d"), alert=table["alert"].map(lambda a: f"{ALERT_ICONS[a]} {a}"))[["Date", "hazard", "country", "alert", "severity", "report"]].rename(
            columns={"hazard": "Hazard", "country": "Country", "alert": "Alert", "severity": "Severity", "report": "Report"}
        ),
        hide_index=True, width="stretch", column_config={"Report": st.column_config.LinkColumn("Report", display_text="open")},
    )
    st.caption("Source: GDACS (Global Disaster Alert and Coordination System, UN and European Commission). The alert level reflects expected humanitarian impact, not economic damage.")


# ---------------------------------------------------------------------------
# 7) VIEW 3: CONFLICT AND UNREST
# ---------------------------------------------------------------------------
def render_conflict() -> None:
    c1, c2, c3, c4 = st.columns([1.2, 2.6, 1.6, 1.6])
    hours = c1.segmented_control("Loaded history", [6, 24, 72], default=24, required=True, format_func=lambda h: f"{h} h", key="rm_hours")
    cats = c2.multiselect("Event types", list(CONFLICT_COLORS), default=list(CONFLICT_COLORS), key="rm_cats")
    min_mentions = c3.slider("Minimum mentions per place", 1, 300, 50, key="rm_minmentions", help="A place is shown when the news mention it at least this many times in the window (all its events added together).")
    relevance = c4.segmented_control(
        "Relevance filter", RELEVANCE_MODES, default="Strict", required=True, key="rm_relevance",
        help="GDELT often misreads articles (film reviews, shops, local crime). Strict keeps only articles whose address "
        "contains conflict vocabulary. Loose adds general politics. Off shows everything.",
    )
    try:
        df = load_gdelt_events(hours)
    except Exception as exc:
        st.error(f"Could not load GDELT events: {exc}")
        return
    total_before = len(df)
    df = apply_relevance(df, relevance)
    df = df[df["category"].isin(cats)]
    st.caption(f"{len(df):,} events kept out of {total_before:,} detected ({relevance.lower()} relevance filter).")
    if df.empty:
        st.info("No event matches these filters.")
        return

    t0, t1 = df["added"].min().to_pydatetime().replace(minute=0, second=0, microsecond=0), df["added"].max().to_pydatetime()
    st.markdown("**Time window**")
    if t1 - t0 >= timedelta(hours=2):
        w0, w1 = st.slider(
            "Time window", min_value=t0, max_value=t1, value=(t0, t1), step=timedelta(hours=1), format="MMM D, HH:mm",
            key=f"rm_conf_range_{hours}", label_visibility="collapsed",
        )
    else:
        w0, w1 = t0, t1
    _timeline(df, "added", "h", "category", CONFLICT_COLORS, (w0, w1))
    view = df[(df["added"] >= w0) & (df["added"] <= w1 + timedelta(minutes=59))]
    totals = view.groupby("place")["mentions"].transform("sum")  # mentions of the whole place, all its events together
    view = view[totals >= min_mentions]
    if view.empty:
        st.info("No place reaches this number of mentions in this window. Lower the minimum.")
        return

    armed = view[view["category"] == "Armed violence"]
    top_country = armed.groupby("country")["mentions"].sum().sort_values(ascending=False)
    _kpis(
        [
            ("Events tracked", f"{len(view):,}", f"{w0:%b %d %H:%M} → {w1:%H:%M} UTC"),
            ("Armed-violence events", f"{len(armed):,}", f"{armed['country'].nunique()} countries"),
            ("Most active (armed violence)", top_country.index[0] if len(top_country) else "n/a", f"{int(top_country.iloc[0]):,} mentions" if len(top_country) else None),
            ("Average tone", f"{view['tone'].mean():.1f}", "lower = more hostile"),
        ]
    )

    # One bubble per place, coloured by the type of event that dominates there.
    by_place = view.groupby(["place", "category"], as_index=False)["mentions"].sum()
    dominant = by_place.sort_values("mentions", ascending=False).drop_duplicates("place").set_index("place")["category"]
    places = view.groupby("place").agg(lat=("lat", "mean"), lon=("lon", "mean"), mentions=("mentions", "sum"), events=("mentions", "size"), tone=("tone", "mean")).reset_index()
    places["category"] = places["place"].map(dominant)
    places = places.sort_values("mentions", ascending=False)  # biggest first, so small bubbles are drawn on top
    places["radius"] = 4 + (0.9 * places["mentions"] ** 0.5).clip(upper=14)
    places["color"] = places["category"].map(lambda c: _rgba(CONFLICT_COLORS[c], 190))
    places["icon"] = places["category"].map(CONFLICT_ICONS)
    places["title"] = places["place"]
    places["subtitle"] = places["category"] + " · " + places["mentions"].astype(int).astype(str) + " mentions"
    places["level"] = places["category"]
    places["detail"] = places["events"].astype(str) + " event(s), " + places["mentions"].astype(int).astype(str) + " mentions, average tone " + places["tone"].round(1).astype(str)
    places["detail"] += places["place"].map(lambda p: f"  \n**Chokepoint:** {CHOKEPOINTS[p]['why']}" if p in CHOKEPOINTS else "")
    places["link"], places["link_label"] = "", ""
    places["country"] = places["place"].map(lambda p: "" if p in CHOKEPOINTS else p.split(", ")[-1])
    places["keyword"] = places["place"].map(lambda p: CHOKEPOINTS[p]["kw"] if p in CHOKEPOINTS else p.split(", ")[0])

    st.markdown("".join(_chip(c, n) for n, c in CONFLICT_COLORS.items()) + "<small>One bubble per place; size = media mentions. A white ring marks a commodity chokepoint with news.</small>", unsafe_allow_html=True)
    map_col, detail_col = st.columns([3, 1.6])
    with map_col:
        clicked = _deck_map(places[MAP_COLUMNS], "conflict", "rm_conf_map", chokepoints=[p for p in places["place"] if p in CHOKEPOINTS])
    with detail_col:
        articles = None
        if clicked:
            here = view[view["place"] == clicked["title"]].sort_values("mentions", ascending=False).drop_duplicates("url").head(8)
            with st.spinner("Reading the headlines..."):
                titles = page_titles(list(here["url"]))
            articles = [
                {"title": title or _slug_title(r.url), "url": r.url, "meta": f"{urlparse(r.url).netloc.replace('www.', '')} · {r.category} · {int(r.mentions)} mentions"}
                for r, title in zip(here.itertuples(), titles)
                if not (relevance != "Off" and title and ENTERTAINMENT.search(title))  # the real headline can reveal an entertainment page
            ]
            seen, unique = set(), []
            for a in articles:  # the same wire story is often republished by several local papers: keep one
                story = re.split(r"\s[|\-–—]\s", a["title"])[0].strip().lower()
                if story not in seen:
                    seen.add(story)
                    unique.append(a)
            articles = unique
        _detail_card(clicked, "Each bubble is a place in the news. Click one to read the articles about it.", articles)

    left, right = st.columns(2)
    with left:
        st.markdown("**Countries by media attention**")
        pivot = (
            view.dropna(subset=["country"]).pivot_table(index="country", columns="category", values="mentions", aggfunc="sum", fill_value=0)
            .reindex(columns=list(CONFLICT_COLORS), fill_value=0)
        )
        st.dataframe(
            pivot.sort_values("Armed violence", ascending=False).head(15).reset_index().rename(columns={"country": "Country"}),
            hide_index=True, width="stretch",
            column_config={"Armed violence": st.column_config.ProgressColumn(format="%d", min_value=0, max_value=int(max(pivot["Armed violence"].max(), 1)))},
        )
    with right:
        st.markdown("**Latest headlines**")
        headlines = load_headlines()
        for h in headlines[:10]:
            st.markdown(f"- [{h['title']}]({h['link']})  \n  <small>{h['source']} · {_ago(h['time'])}</small>", unsafe_allow_html=True)
        if not headlines:
            st.caption("No matching headlines right now.")
    st.caption(
        "Source: GDELT 2.0, events extracted automatically from news in many languages. It measures media attention, not verified facts: "
        "mentions are not casualties, and automatic coding makes mistakes (the relevance filter removes much of it, not all). "
        "Headlines are read from the article pages when you click a bubble. Use it to spot where to look."
    )


# ---------------------------------------------------------------------------
# 8) VIEW 4: COMMODITY EXPOSURE
# ---------------------------------------------------------------------------
@st.cache_data(ttl=3600, show_spinner="Checking news attention at chokepoints (GDELT, about 60 s)...")
def load_chokepoint_attention() -> pd.DataFrame:
    rows = []
    for name, info in CHOKEPOINTS.items():
        ratio = None
        try:
            resp = requests.get(
                "https://api.gdeltproject.org/api/v2/doc/doc",
                params={"query": info["query"], "mode": "timelinevol", "format": "json", "timespan": "7d"}, headers=HEADERS, timeout=40,
            )
            values = [p["value"] for p in resp.json()["timeline"][0]["data"]]
            last_day, week = sum(values[-24:]) / len(values[-24:]), sum(values) / len(values)
            ratio = last_day / week if week else None  # >1 = more coverage than usual this week
        except Exception:
            pass
        rows.append({"Chokepoint": name, "Attention (last 24 h vs 7-day average)": ratio})
        time.sleep(5.5)  # GDELT allows roughly one request every 5 seconds
    return pd.DataFrame(rows)


def render_exposure() -> None:
    cat_col, com_col = st.columns(2)
    category = cat_col.segmented_control("Category", list(CATALOG), default="Energy", required=True, key="rm_category")
    items = CATALOG[category]["items"]
    commodity = com_col.selectbox("Commodity", list(items), key=f"rm_commodity_{category}")
    try:
        production = load_production(items[commodity].url)
        events = apply_relevance(load_gdelt_events(24), "Strict")
    except Exception as exc:
        st.error(f"Could not load the data: {exc}")
        return
    try:
        gdacs = load_gdacs()
    except Exception:  # the table still works without the disaster column
        gdacs = None
        st.warning("Disaster alerts (GDACS) are temporarily unreachable: that column is empty.")

    year = _default_year(production)
    top = production[production["year"] == year].nlargest(10, "value").copy()
    top["Share of production"] = top["value"] / production[production["year"] == year]["value"].sum() * 100

    if gdacs is not None:
        month = gdacs[gdacs["end"] >= pd.Timestamp(_now()) - pd.Timedelta(days=30)]
        alerts = month[month["alert"] != "Green"].explode("iso3_all").dropna(subset=["iso3_all"]).groupby("iso3_all")["alert"].agg(list)
    else:
        alerts = pd.Series(dtype=object)
    armed = events[events["category"] == "Armed violence"].groupby("iso3")["mentions"].sum()
    protests = events[events["category"] == "Protests & unrest"].groupby("iso3")["mentions"].sum()

    def alert_text(iso3: str) -> str:
        if gdacs is None:
            return "n/a"
        found = alerts.get(iso3, [])
        if not found:
            return "none"
        return " · ".join(f"{found.count(level)} {level.lower()}" for level in ("Red", "Orange") if found.count(level))

    table = pd.DataFrame(
        {
            "Country": top["country"].values,
            f"Share of {commodity.lower()} output ({year})": top["Share of production"].round(1).values,
            "Disaster alerts, 30 days (orange / red)": [alert_text(i) for i in top["iso3"]],
            "Armed-violence mentions, 24 h": [int(armed.get(i, 0)) for i in top["iso3"]],
            "Protest mentions, 24 h": [int(protests.get(i, 0)) for i in top["iso3"]],
        }
    )
    st.subheader(f"Top {commodity.lower()} producers and current risk signals")
    st.dataframe(
        table, hide_index=True, width="stretch",
        column_config={f"Share of {commodity.lower()} output ({year})": st.column_config.ProgressColumn(format="%.1f%%", min_value=0, max_value=float(table.iloc[:, 1].max()))},
    )
    st.caption(
        "These are signals to watch, not forecasts of supply loss: a disaster alert or news coverage does not mean "
        "production is affected. Production shares come from the Supply Map data."
    )

    st.subheader("Chokepoints")
    hits = events[events["choke"].notna()].groupby("choke").agg(ev=("mentions", "size"), mentions=("mentions", "sum"))
    base = pd.DataFrame(
        {
            "Chokepoint": list(CHOKEPOINTS),
            "Why it matters": [v["why"] for v in CHOKEPOINTS.values()],
            "Conflict events, 24 h": [int(hits["ev"].get(n, 0)) for n in CHOKEPOINTS],
            "Mentions, 24 h": [int(hits["mentions"].get(n, 0)) for n in CHOKEPOINTS],
        }
    )
    if st.toggle("Also compare with the usual media attention (takes about a minute)", key="rm_choke"):
        base = base.merge(load_chokepoint_attention(), on="Chokepoint")
        st.dataframe(
            base, hide_index=True, width="stretch",
            column_config={"Attention (last 24 h vs 7-day average)": st.column_config.NumberColumn(format="%.2fx", help="1.0x = a normal amount of coverage; above 1 = more than usual.")},
        )
    else:
        st.dataframe(base, hide_index=True, width="stretch")


# ---------------------------------------------------------------------------
# 9) THE PAGE
# ---------------------------------------------------------------------------
def _status_strip() -> None:
    """One line at the top of the page: how many serious alerts are open right now."""
    try:
        recent = load_gdacs()
    except Exception:
        return
    now = pd.Timestamp(_now())
    week = recent[(recent["end"] >= now - pd.Timedelta(days=7)) | recent["current"]]
    red, orange = int((week["alert"] == "Red").sum()), int((week["alert"] == "Orange").sum())
    st.markdown(
        _chip(ALERT_COLORS["Red"], f"{red} red alert{'s' if red != 1 else ''}") + _chip(ALERT_COLORS["Orange"], f"{orange} orange alert{'s' if orange != 1 else ''}"),
        unsafe_allow_html=True,
    )


def render_risk_monitor() -> None:
    st.title("Risk Monitor")
    st.caption("Natural disasters, conflict and political unrest, and what they mean for commodity supply.")
    _status_strip()
    # A selector (not st.tabs) so that only the chosen view downloads its data.
    view = st.segmented_control(
        "View", ["Live", "Natural disasters", "Conflict & unrest", "Commodity exposure"], default="Live", required=True, key="rm_view"
    )
    {"Live": render_live, "Natural disasters": render_natural, "Conflict & unrest": render_conflict, "Commodity exposure": render_exposure}[view]()

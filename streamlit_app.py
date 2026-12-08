"""Optional Streamlit view over the same database.

The main dashboard lives in web/ and needs no extra packages. This page is a
smaller second view for anyone who wants to show Streamlit in the project.

    pip install streamlit folium pandas
    streamlit run streamlit_app.py

It only reads the database, so it can run next to the main app.
"""

from __future__ import annotations

from datetime import datetime, timezone

import folium
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

try:  # nicer interaction when the helper package is installed
    from streamlit_folium import st_folium
except ImportError:  # plain folium HTML is enough
    st_folium = None

from traffic_watch import config, pipeline, store
from traffic_watch.seed import ensure_demo_data

BLUE = "#1f5fcc"
GREY = "#7d838c"
INK = "#1c1f24"
PALE = "#cfd2d7"
LEVEL_COLOUR = {"L": BLUE, "M": GREY, "H": INK}
LEVEL_NAME = {"L": "Light", "M": "Moderate", "H": "Heavy"}

st.set_page_config(page_title="Traffic Watch", page_icon="🚦", layout="wide")

st.markdown(
    """
    <style>
      .block-container {padding-top: 2rem; max-width: 1180px;}
      h1, h2, h3 {letter-spacing: -0.02em; color: #1c1f24;}
      .tw-sub {color: #7d838c; margin-top: -0.6rem;}
      .tw-card {border: 1px solid #e2e4e7; border-radius: 10px; padding: 14px 16px;}
      div[data-testid="stMetricValue"] {font-size: 1.6rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Traffic Watch")
st.markdown('<p class="tw-sub">Chennai roads · Markers and lines use OpenStreetMap</p>',
            unsafe_allow_html=True)


@st.cache_data(ttl=30)
def load_overview():
    return pipeline.overview()


@st.cache_data(ttl=30)
def load_accidents():
    return pipeline.accidents_payload(store.accident_rows())


@st.cache_data(ttl=30)
def load_segment(segment_id: str):
    return pipeline.segment_report(segment_id)


ensure_demo_data()
data = load_overview()
accidents = load_accidents()

# --- summary
heavy = data["counts"]["H"]
soon = [r for r in data["roads"] if r["prediction"]["heavy_risk"] >= data["warn_threshold"]]
c1, c2, c3, c4 = st.columns(4)
c1.metric("Roads reporting", f"{sum(1 for r in data['roads'] if r['level'])}/{len(data['roads'])}")
c2.metric("Vehicles in view", f"{data['total_vehicles']:,}")
c3.metric("Heavy now", heavy)
c4.metric("Accident records", f"{data['total_accidents']:,}")

st.write("")

# --- map
left, right = st.columns([2, 1])

with left:
    st.subheader("Road map")
    fmap = folium.Map(
        location=config.MAP_CENTER, zoom_start=config.MAP_ZOOM,
        tiles="OpenStreetMap", control_scale=True,
    )
    for road in data["roads"]:
        colour = LEVEL_COLOUR.get(road["level"], PALE)
        folium.PolyLine(
            road["coords"], color=colour, weight=6 if road["level"] else 3,
            opacity=0.92 if road["level"] else 0.5,
            tooltip=f"{road['name']} · {LEVEL_NAME.get(road['level'], 'No data')}",
        ).add_to(fmap)
    for spot in data["hotspots"]:
        folium.CircleMarker(
            [spot["lat"], spot["lon"]],
            radius=6 + spot["intensity"] * 10,
            color=INK, weight=1.5, fill=True, fill_color="#ffffff",
            fill_opacity=0.3, dash_array="4 3",
            tooltip=f"{spot['count']} accidents · {spot['severe']} severe",
        ).add_to(fmap)
    if st_folium is not None:
        st_folium(fmap, height=440, use_container_width=True, returned_objects=[])
    else:
        components.html(fmap._repr_html_(), height=460, scrolling=False)

with right:
    st.subheader("Watch next")
    top = sorted(
        [r for r in data["roads"] if r["level"]],
        key=lambda r: r["prediction"]["heavy_risk"], reverse=True,
    )[:5]
    if top:
        for road in top:
            risk = road["prediction"]["heavy_risk"]
            st.markdown(f"**{road['name']}**  \n"
                        f"{LEVEL_NAME[road['level']]} now · {round(risk * 100)}% chance of heavy next")
            st.progress(min(risk, 1.0))
    else:
        st.caption("No readings yet. Start a camera in the main dashboard.")

st.divider()

# --- one road
st.subheader("One road at a time")
names = {r["id"]: r["name"] for r in data["roads"]}
segment_id = st.selectbox("Road", list(names), format_func=lambda k: names[k])
report = load_segment(segment_id)
chain = report["chain"]
pred = report["prediction"]
acc = report["accuracy"]

a, b, c = st.columns(3)
a.metric("Vehicles now", report["latest"]["vehicles"] if report["latest"] else "—")
b.metric("Most likely next", pred["next_best_name"])
c.metric("Chance of heavy next", f"{round(pred['heavy_risk'] * 100)}%")

st.write("Transition matrix. Rows add up to 1.")
matrix_df = pd.DataFrame(
    {f"{LEVEL_NAME[b]} next": [chain["matrix"][a][b] for a in chain["states"]]
     for b in chain["states"]},
    index=[f"{LEVEL_NAME[a]} now" for a in chain["states"]],
)
st.dataframe(matrix_df, use_container_width=True)

if acc["accuracy"] is not None:
    st.caption(
        f"Tested on {acc['tested']:,} steps: right {round(acc['accuracy'] * 100)}% of the time, "
        f"against {round(acc['baseline'] * 100)}% for always guessing the most common level."
    )
else:
    st.caption("Not enough readings yet for the blind test.")

history = store.readings(segment_id, 80)
if history:
    chart_df = pd.DataFrame({
        "vehicles": [h["vehicles"] for h in history],
        "level": [h["level"] for h in history],
    }, index=pd.to_datetime([h["ts"] for h in history]))
    st.line_chart(chart_df["vehicles"], height=180, color=BLUE)

st.divider()

# --- accidents
st.subheader("Accident spots")
left2, right2 = st.columns([1, 1])
with left2:
    st.write("Busiest cells")
    rows = [
        {
            "area": h["areas"][0][0] if h["areas"] else f"{h['lat']:.3f}, {h['lon']:.3f}",
            "road": h["roads"][0][0] if h["roads"] else "",
            "accidents": h["count"],
            "severe": h["severe"],
        }
        for h in accidents["hotspots"][:8]
    ]
    if rows:
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.caption("No hotspots yet.")
with right2:
    by_hour = pd.DataFrame(accidents["by_hour"]).set_index("hour")
    st.write("By hour of day")
    st.bar_chart(by_hour, height=240, color=BLUE)

st.caption(
    "Sample accidents are made-up records spread along real roads. "
    f"Last refresh {datetime.now(timezone.utc).strftime('%H:%M')} UTC."
)

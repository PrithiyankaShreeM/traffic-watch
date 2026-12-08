# Traffic Watch

A traffic dashboard for Chennai roads. A camera counts vehicles, a Markov chain
guesses what the traffic level will be next, and accident records show where
crashes cluster. Everything is drawn on an OpenStreetMap map.

Built to match the report *Smart Traffic Congestion Prediction and Accident
Hotspot Detection Using Markov Chains and Statistical Analysis*.

---

## Start it

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt     # numpy + opencv
.venv/bin/python -m traffic_watch
```

Open <http://localhost:8000>.

The first start fills the database with seven days of traffic readings and 260
sample accidents, so the charts and the chain have history to work with. Swap in
your own data from the **Data** page whenever you like.

### Optional extras

| Want | Do this | What changes |
| --- | --- | --- |
| Real object detection | `pip install ultralytics` | The camera switches to YOLO + ByteTrack and names cars, bikes, buses and trucks |
| A Streamlit page | `pip install streamlit folium pandas` then `streamlit run streamlit_app.py` | A second, simpler view over the same database |

Nothing else is needed: the web server uses only the Python standard library,
and Leaflet is bundled in `web/vendor/`.

---

## What is on each page

**Overview** — one map of the city. Blue, grey and near-black lines show Light,
Moderate and Heavy traffic. Dashed rings mark accident spots. Below the map: the
road table, current alerts and a "watch next" list sorted by the chance of heavy
traffic.

**Roads & camera** — pick a road. Start the demo camera (drawn in memory, no
hardware needed) or try the webcam attached to the machine. You see the counted
vehicles, the reading history, the probability bars for the next reading and the
transition matrix itself. No camera nearby? Type a count by hand; it goes into
the same table the chain learns from.

**Accidents** — totals, the busiest spots, accidents by hour, by severity and by
road, and the full hotspot table.

**How it works** — the three steps with the real numbers behind them, plus a
blind test of the chain so you can see how often it is right.

**Data** — what is loaded, a CSV upload for your own accident records, a check on
which detector is available, and buttons to rebuild or clear the demo.

---

## How the parts work

### 1. Counting vehicles (`traffic_watch/camera.py`)

* **OpenCV counter** (always available): background subtraction, a wide
  morphological kernel that joins the front and back edges of a moving car,
  a minimum blob size, and a merge/split pass so two close cars stay two cars.
  Blob counting only sees moving vehicles, so the result is multiplied by a
  calibration factor of 1.45 to estimate how many vehicles are actually in view.
* **YOLO counter** (when `ultralytics` is installed): COCO classes 2, 3, 5 and 7
  with ByteTrack ids. No calibration factor is used.

A reading is stored every 30 seconds and is the **median** of the samples in
that window, so one bad frame cannot move the result.

### 2. Levels (`traffic_watch/config.py`)

| Share of the road's easy capacity | Level | Colour on the map |
| --- | --- | --- |
| under 25% | Light | blue |
| 25% to 55% | Moderate | grey |
| above 55% | Heavy | near-black |

Capacity is set per road, so a narrow road and a wide arterial are not judged by
the same vehicle count.

### 3. The Markov chain (`traffic_watch/markov.py`)

Every reading is `L`, `M` or `H`. The chain counts how often one level followed
another, adds a small smoothing value (0.5) so unseen transitions do not read as
exactly zero, and builds a 3×3 table. The row for the current level gives the
chances for the next reading. Raising the matrix to the third power gives the
three-readings-ahead view.

The **chain test score** hides one transition at a time, rebuilds the row without
it, then guesses it back. It is compared with always guessing the most common
level, which is the honest baseline.

### 4. Accident hotspots (`traffic_watch/hotspots.py`)

Accidents are grouped into grid cells of about 450 m. A cell counts as a hotspot
when it holds at least four accidents and either beats the average cell or sits
next to another busy cell. The score is

```
score = count + severe × 0.4 + neighbours × 0.25
```

All of that is counting, not prediction. Congestion and accidents are shown
together but judged separately, as the report says.

### 5. Alerts (`traffic_watch/pipeline.py`)

Written after every reading: one alert when a road is Heavy right now, and one
when the chain puts the chance of heavy traffic next above 40%. The two kinds are
labelled *Now* and *Next* so a guess is never mistaken for a fact.

---

## Colours

The layout follows a 60:30:10 split:

* **60% white** — page, cards, tables, popups.
* **30% grey** — sidebar, borders, text, secondary data and the Moderate level.
* **10% blue** — active navigation, primary buttons, links and the Light level.

Traffic levels use blue, grey and near-black on purpose: the three levels stay
distinguishable without adding a green/amber/red traffic-light palette that would
break the split. Every colour lives in one place, the `:root` block of
`web/styles.css`.

---

## Files

```
traffic_watch/
  config.py      roads, capacities, level thresholds, map centre
  store.py       SQLite tables and queries
  markov.py      transition counts, matrix, forecast, blind test
  hotspots.py    grid clustering and accident statistics
  camera.py      OpenCV / YOLO counters, demo scene, camera worker
  demo_data.py   sample accidents and the time-of-day traffic shape
  seed.py        first-run history
  pipeline.py    joins readings, chain and alerts
  server.py      small HTTP server, JSON API and static files
web/             dashboard (index.html, styles.css, app.js, Leaflet)
streamlit_app.py optional second view
tests/           checks for the chain, the hotspots and the API
```

## Tests

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q
```

## Data notes

* Road lines are hand-made approximations of real Chennai roads. They are close
  enough to place cameras and colour a map, not survey accurate.
* Sample accidents are invented records spread along those roads. They are
  tagged `source = sample` and can be deleted in one click.
* Your own CSV needs `lat` and `lon` columns. `date`, `severity`, `road`, `area`,
  `weather` and `vehicles` are optional. Rows outside Chennai are skipped. There
  is an example file at `/sample-accidents.csv`.
* OpenStreetMap tiles are subject to the
  [tile usage policy](https://operations.osmfoundation.org/policies/tiles/).
  For heavy use, run your own tile server or use a provider.

"""Settings that the whole app shares.

Road geometry below is a hand-made, approximate outline of well known Chennai
roads. It is only used to place camera markers and draw coloured lines, so the
lines are close to the real roads but not survey accurate.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "traffic_watch.db"
WEB_DIR = ROOT / "web"

APP_NAME = "Traffic Watch"
APP_TAGLINE = "Watch traffic, see what is coming, find the accident spots."

# --- Traffic states -------------------------------------------------------
# L = light traffic, M = moderate, H = heavy
STATES = ("L", "M", "H")
STATE_NAMES = {"L": "Light", "M": "Moderate", "H": "Heavy"}

# A reading covers this many seconds of video.
READING_WINDOW_SECONDS = 30

# Ratio of vehicles to the segment's comfortable capacity.
# Under 0.25 the road is flowing, over 0.55 it is packed.
LOW_MAX_RATIO = 0.25
HEAVY_MIN_RATIO = 0.55

# How many recent readings are used to train the Markov chain for one segment.
HISTORY_LIMIT = 900

# Probability of heavy traffic in the next reading that raises a warning.
PREDICTION_WARN_PROBABILITY = 0.40

MAP_CENTER = (13.0450, 80.2350)
MAP_ZOOM = 12

# Demo camera: how often a new reading is written while it is switched on.
DEMO_TICK_SECONDS = 12

# Road segments. "capacity" is roughly how many vehicles fill the visible road
# area at once, which is what the level thresholds are compared against.
SEGMENTS = [
    {
        "id": "anna-salai",
        "name": "Anna Salai (Mount Road)",
        "area": "Teynampet",
        "camera": "CCTV 01 - Teynampet junction",
        "capacity": 26,
        "coords": [
            [13.0602, 80.2752], [13.0520, 80.2640], [13.0440, 80.2540],
            [13.0360, 80.2455], [13.0305, 80.2380], [13.0225, 80.2300],
            [13.0140, 80.2208],
        ],
    },
    {
        "id": "poonamallee-high-road",
        "name": "Poonamallee High Road",
        "area": "Kilpauk",
        "camera": "CCTV 02 - Kilpauk",
        "capacity": 24,
        "coords": [
            [13.0812, 80.2755], [13.0790, 80.2600], [13.0768, 80.2450],
            [13.0748, 80.2300], [13.0730, 80.2150], [13.0715, 80.2005],
            [13.0708, 80.1902],
        ],
    },
    {
        "id": "gst-road",
        "name": "GST Road",
        "area": "Guindy to Tambaram",
        "camera": "CCTV 03 - Chromepet",
        "capacity": 28,
        "coords": [
            [13.0102, 80.2205], [12.9880, 80.2060], [12.9700, 80.1950],
            [12.9510, 80.1830], [12.9330, 80.1690], [12.9200, 80.1600],
        ],
    },
    {
        "id": "omr",
        "name": "Rajiv Gandhi Salai (OMR)",
        "area": "Perungudi",
        "camera": "CCTV 04 - Perungudi toll",
        "capacity": 30,
        "coords": [
            [12.9905, 80.2412], [12.9670, 80.2430], [12.9430, 80.2400],
            [12.9180, 80.2340], [12.8880, 80.2280], [12.8530, 80.2245],
            [12.8250, 80.2205],
        ],
    },
    {
        "id": "inner-ring-road",
        "name": "Jawaharlal Nehru Salai",
        "area": "Koyambedu to Ashok Pillar",
        "camera": "CCTV 05 - Koyambedu",
        "capacity": 24,
        "coords": [
            [13.0700, 80.1945], [13.0580, 80.1955], [13.0440, 80.1985],
            [13.0320, 80.2010], [13.0210, 80.2050], [13.0140, 80.2105],
        ],
    },
    {
        "id": "sardar-patel-road",
        "name": "Sardar Patel Road",
        "area": "Adyar",
        "camera": "CCTV 06 - IIT gate",
        "capacity": 20,
        "coords": [
            [13.0060, 80.2405], [13.0080, 80.2330], [13.0095, 80.2255],
            [13.0105, 80.2190], [13.0120, 80.2120],
        ],
    },
    {
        "id": "nelson-manickam-road",
        "name": "Nelson Manickam Road",
        "area": "Aminjikarai",
        "camera": "CCTV 07 - Aminjikarai",
        "capacity": 18,
        "coords": [
            [13.0790, 80.2200], [13.0720, 80.2215], [13.0660, 80.2230],
            [13.0600, 80.2245], [13.0540, 80.2260],
        ],
    },
    {
        "id": "velachery-main-road",
        "name": "Velachery Main Road",
        "area": "Velachery",
        "camera": "CCTV 08 - Velachery bus depot",
        "capacity": 19,
        "coords": [
            [13.0220, 80.2080], [13.0180, 80.2100], [13.0110, 80.2130],
            [13.0040, 80.2160], [12.9970, 80.2190],
        ],
    },
    {
        "id": "marina-salai",
        "name": "Kamarajar Salai",
        "area": "Marina Beach",
        "camera": "CCTV 09 - Lighthouse",
        "capacity": 21,
        "coords": [
            [13.0680, 80.2850], [13.0570, 80.2835], [13.0470, 80.2810],
            [13.0380, 80.2785], [13.0300, 80.2760],
        ],
    },
    {
        "id": "mount-poonamallee-road",
        "name": "Mount Poonamallee Road",
        "area": "Ramapuram",
        "camera": "CCTV 10 - Ramapuram",
        "capacity": 22,
        "coords": [
            [13.0355, 80.1855], [13.0310, 80.1950], [13.0260, 80.2050],
            [13.0205, 80.2130], [13.0140, 80.2190],
        ],
    },
]

SEGMENTS_BY_ID = {s["id"]: s for s in SEGMENTS}


def segment_level(count: int, capacity: int) -> str:
    """Turn a vehicle count into L, M or H for one road."""
    ratio = count / max(capacity, 1)
    if ratio < LOW_MAX_RATIO:
        return "L"
    if ratio < HEAVY_MIN_RATIO:
        return "M"
    return "H"


def level_ratio(count: int, capacity: int) -> float:
    return min(count / max(capacity, 1), 1.0)

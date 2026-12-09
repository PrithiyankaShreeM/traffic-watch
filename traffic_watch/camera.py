"""Camera input, vehicle detection and counting.

Two ways to count vehicles:

* YOLO      - used when `ultralytics` is installed. Detects cars, motorcycles,
              buses and trucks, and can track them with ByteTrack.
* Classic   - built in fallback that needs only OpenCV. It removes the empty
              road background and counts the vehicle-sized blobs that move.

The demo source draws a small traffic scene in memory, so the whole pipeline
can be shown on a laptop without a camera attached.
"""

from __future__ import annotations

import random
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import config, store
from .demo_data import local_now, traffic_shape

try:  # OpenCV is needed for any real frame work.
    import cv2
    import numpy as np
    HAS_CV = True
except Exception:  # pragma: no cover - only when OpenCV is missing
    HAS_CV = False

try:  # YOLO is optional and heavy; the classic counter always works.
    from ultralytics import YOLO  # type: ignore
    HAS_YOLO = True
except Exception:  # pragma: no cover
    HAS_YOLO = False


VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}


# ---------------------------------------------------------------- detection
class ClassicCounter:
    """Background subtraction + blob size filter, using OpenCV only."""

    name = "OpenCV motion counter"

    def __init__(self) -> None:
        self.bg = cv2.createBackgroundSubtractorMOG2(
            history=240, varThreshold=26, detectShadows=False
        ) if HAS_CV else None
        self.min_area = 700
        self.max_area = 12000
        # Motion counting only sees vehicles that are moving, so it reports low
        # on a busy road. This factor turns that reading into an estimate of how
        # many vehicles are actually in view. YOLO needs no such correction.
        self.calibration = 1.45

    def analyse(self, frame, region: tuple[int, int, int, int] | None = None):
        if not HAS_CV:
            return {"vehicles": 0, "boxes": [], "mask": None, "counted": {}}
        x0, y0, x1, y1 = region or (0, 0, frame.shape[1], frame.shape[0])
        roi = frame[y0:y1, x0:x1]
        mask = self.bg.apply(roi)
        mask = cv2.medianBlur(mask, 5)
        # A moving car leaves two thin edges. A wide kernel joins them into one body.
        wide = cv2.getStructuringElement(cv2.MORPH_RECT, (23, 7))
        mask = cv2.dilate(mask, wide, iterations=2)
        mask = cv2.erode(mask, wide, iterations=1)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, wide, iterations=2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

        boxes = []
        for c in contours:
            area = cv2.contourArea(c)
            if area < self.min_area or area > self.max_area * 2:
                continue
            bx, by, bw, bh = cv2.boundingRect(c)
            if bh == 0:
                continue
            ratio = bw / bh
            # Vehicles in a road camera look like wide boxes, not thin posts.
            if ratio < 0.9 or ratio > 6.0:
                continue
            boxes.append((bx + x0, by + y0, bw, bh))

        # A single car can break into two blobs; merge boxes that overlap a lot.
        boxes = _merge_boxes(boxes)
        # Two cars close together can join into one long blob; split those back.
        boxes = _split_long_boxes(boxes)
        mask_small = cv2.resize(mask, (frame.shape[1] // 2, frame.shape[0] // 2))
        return {
            "vehicles": min(len(boxes), 120),
            "boxes": boxes,
            "mask": mask_small,
        }


def _split_long_boxes(boxes):
    if not boxes:
        return boxes
    widths = sorted(b[2] for b in boxes if 40 <= b[2] <= 110)
    typical = widths[len(widths) // 2] if widths else 70
    if typical <= 0:
        return boxes
    out = []
    for bx, by, bw, bh in boxes:
        parts = max(1, min(6, int(round(bw / typical))))
        if parts == 1:
            out.append((bx, by, bw, bh))
            continue
        step = bw / parts
        for i in range(parts):
            out.append((int(bx + i * step), by, int(step), bh))
    return out


def _merge_boxes(boxes, gap: int = 14):
    merged: list[list[int]] = []
    for bx, by, bw, bh in boxes:
        for m in merged:
            if (abs(bx - m[0]) < gap and abs(by - m[1]) < gap):
                m[0] = min(m[0], bx)
                m[1] = min(m[1], by)
                m[2] = max(m[2], bx + bw) - m[0]
                m[3] = max(m[3], by + bh) - m[1]
                break
        else:
            merged.append([bx, by, bw, bh])
    return [tuple(m) for m in merged]


class YoloCounter:
    """YOLO detection with ByteTrack ids, when ultralytics is available."""

    name = "YOLO + ByteTrack"
    calibration = 1.0

    def __init__(self, model_path: str = "yolov8n.pt") -> None:
        self.model = YOLO(model_path)

    def analyse(self, frame, region=None):
        x0, y0, x1, y1 = region or (0, 0, frame.shape[1], frame.shape[0])
        results = self.model.track(
            frame[y0:y1, x0:x1], persist=True, verbose=False,
            conf=0.28, classes=list(VEHICLE_CLASSES),
        )
        boxes = []
        counted: dict[str, int] = {}
        for r in results:
            for b in r.boxes:
                cls_id = int(b.cls[0])
                label = VEHICLE_CLASSES.get(cls_id, "car")
                bx1, by1, bx2, by2 = (int(v) for v in b.xyxy[0])
                boxes.append((bx1 + x0, by1 + y0, bx2 - bx1, by2 - by1))
                counted[label] = counted.get(label, 0) + 1
        return {"vehicles": len(boxes), "boxes": boxes, "mask": None, "counted": counted}


def make_counter(use_yolo: bool = False):
    if use_yolo and HAS_YOLO:
        try:
            return YoloCounter()
        except Exception:
            pass
    return ClassicCounter()


# ------------------------------------------------------------- demo footage
class DemoScene:
    """A tiny synthetic junction, drawn with OpenCV, used as a stand-in camera.

    The number of cars follows the time of day, so the demo looks calm at 3 in
    the morning and busy at 6 in the evening, the same way the stored history
    does.
    """

    W, H = 720, 420
    LANES = [168, 222, 276, 330]     # lane centres, 54 px apart
    DIRS = [1, -1, 1, -1]           # travel direction per lane
    ROAD_TOP, ROAD_BOTTOM = 138, 362

    def __init__(self, segment_id: str, seed: int = 7) -> None:
        self.segment_id = segment_id
        self.rng = random.Random(seed + abs(hash(segment_id)) % 1000)
        self.cars: list[dict[str, Any]] = []
        cap = config.SEGMENTS_BY_ID[segment_id]["capacity"]
        self.now = local_now()
        target = traffic_shape(segment_id, self.now.hour, self.now.minute)
        want = int(max(3, min(cap * 0.92, 3 + target * cap * 0.8)))
        for _ in range(want):
            for _try in range(40):
                car = self._make_car()
                if self._fits(car):
                    self.cars.append(car)
                    break

    def _make_car(self) -> dict[str, Any]:
        lane = self.rng.randrange(len(self.LANES))
        w = self.rng.randint(42, 62)
        return {
            "x": float(self.rng.randint(0, self.W - w)),
            "lane": lane,
            "w": w,
            "h": 22 if w < 52 else 26,
            "speed": self.rng.uniform(1.5, 2.8),
            # RGB, converted to BGR when drawn
            "colour": self.rng.choice([
                (238, 240, 243), (216, 220, 226), (188, 194, 202),
                (150, 158, 168), (31, 95, 204), (126, 132, 140),
            ]),
            "kind": self.rng.choice(["car", "car", "car", "car", "bike", "bus"]),
        }

    def _fits(self, car: dict[str, Any]) -> bool:
        for other in self.cars:
            if other["lane"] != car["lane"]:
                continue
            gap = abs((other["x"] + other["w"] / 2) - (car["x"] + car["w"] / 2))
            if gap < (other["w"] + car["w"]) / 2 + 22:
                return False
        return True

    def _recycle(self, car: dict[str, Any]) -> None:
        fresh = self._make_car()
        car.update(fresh)
        car["x"] = -car["w"] - 12 if self.DIRS[car["lane"]] > 0 else self.W + 12

    def frame(self):
        img = np.full((self.H, self.W, 3), 104, dtype=np.uint8)
        img[self.ROAD_TOP:self.ROAD_BOTTOM] = (58, 60, 63)          # asphalt
        img[self.ROAD_TOP - 12:self.ROAD_TOP] = (206, 208, 210)     # kerb
        img[self.ROAD_BOTTOM:self.ROAD_BOTTOM + 12] = (206, 208, 210)

        for y in (self.LANES[0] + 27, self.LANES[1] + 27, self.LANES[2] + 27):
            for x in range(0, self.W, 64):
                cv2.rectangle(img, (x + 8, y), (x + 44, y + 3), (198, 200, 202), -1)

        def bgr(rgb):
            return (rgb[2], rgb[1], rgb[0])

        for car in self.cars:
            car["x"] += car["speed"] * self.DIRS[car["lane"]]
            if car["x"] > self.W + 20 or car["x"] < -140:
                self._recycle(car)
                continue
            x, w, h = int(car["x"]), car["w"], car["h"]
            y = self.LANES[car["lane"]] - h // 2
            if car["kind"] == "bus":
                bus_w = w + 24
                cv2.rectangle(img, (x, y - 7), (x + bus_w, y + h + 7), (26, 28, 32), -1)
                cv2.rectangle(img, (x + 2, y - 5), (x + bus_w - 2, y + h + 5), bgr(car["colour"]), -1)
                for wx in range(x + 8, x + bus_w - 14, 16):
                    cv2.rectangle(img, (wx, y - 2), (wx + 10, y + 4), (70, 78, 88), -1)
            elif car["kind"] == "bike":
                bw2, bh2 = int(w * 0.6), int(h * 0.8)
                bx2 = x + (w - bw2) // 2
                by2 = y + (h - bh2) // 2 + 2
                cv2.rectangle(img, (bx2 - 1, by2 - 1), (bx2 + bw2 + 1, by2 + bh2 + 1),
                              (28, 30, 34), -1)
                cv2.rectangle(img, (bx2 + 1, by2 + 1), (bx2 + bw2 - 1, by2 + bh2 - 1),
                              bgr(car["colour"]), -1)
            else:
                # body, roof, wheels
                cv2.rectangle(img, (x, y + 4), (x + w, y + h - 4), bgr(car["colour"]), -1)
                cv2.rectangle(img, (x + int(w * 0.22), y - 3), (x + int(w * 0.78), y + 6),
                              bgr(car["colour"]), -1)
                cv2.rectangle(img, (x + int(w * 0.26), y - 1), (x + int(w * 0.74), y + 5),
                              (74, 82, 92), -1)
                cv2.circle(img, (x + int(w * 0.24), y + h - 4), 5, (24, 26, 30), -1)
                cv2.circle(img, (x + int(w * 0.76), y + h - 4), 5, (24, 26, 30), -1)

        noise = np.random.default_rng(int(time.time() * 10) % 99999).integers(
            0, 7, img.shape, dtype=np.uint8
        )
        return cv2.add(img, noise.astype(img.dtype))


# ------------------------------------------------------------------- worker
class CameraWorker:
    """Runs one camera, writes a reading every config.READING_WINDOW_SECONDS."""

    def __init__(self, segment_id: str, source: str = "demo",
                 use_yolo: bool = False, video_path: str | None = None) -> None:
        self.segment_id = segment_id
        self.source = source
        self.video_path = video_path
        self.counter = make_counter(use_yolo)
        self.running = False
        self.thread: threading.Thread | None = None
        self.scene: DemoScene | None = None
        self.capture = None
        self.latest_jpeg: bytes | None = None
        self.samples: deque[int] = deque(maxlen=24)
        self.detected = 0
        self.started_at: str | None = None
        self.status = "idle"
        self.error: str | None = None
        self._window_started = 0.0
        self._last_push = 0.0

    # ---- lifecycle
    def start(self) -> None:
        if self.running:
            return
        if not HAS_CV:
            self.status = "error"
            self.error = "OpenCV is not installed on this server."
            return
        if self.source == "demo":
            self.scene = DemoScene(self.segment_id)
        else:
            self.capture = _open_capture(self.source, self.video_path)
            if self.capture is None:
                self.status = "error"
                self.error = "Could not open the camera or video file."
                return
        self.running = True
        self.status = "running"
        self.error = None
        self.started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        self.samples.clear()
        self._window_started = self._last_push = time.time()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self.running = False
        if self.capture is not None:
            try:
                self.capture.release()
            except Exception:
                pass
            self.capture = None
        self.status = "idle"

    # ---- loop
    def _loop(self) -> None:
        failures = 0
        while self.running:
            t0 = time.time()
            frame = self._next_frame()
            if frame is None:
                failures += 1
                if failures > 40:
                    self.status = "error"
                    self.error = "The video source stopped sending frames."
                    self.running = False
                    break
                time.sleep(0.2)
                continue
            failures = 0
            try:
                result = self.counter.analyse(frame)
            except Exception as exc:  # keep the camera alive if the model stutters
                self.error = f"Detection problem: {exc}"
                result = {"vehicles": len(self.samples) and self.samples[-1], "boxes": [], "mask": None}
            self.detected = int(result["vehicles"])
            self.samples.append(self.detected)
            self.latest_jpeg = self._preview(frame, result)

            if time.time() - self._last_push >= config.READING_WINDOW_SECONDS:
                self._push_reading()
                self._last_push = time.time()
            # Aim for ~8 frames a second so the CPU stays cool.
            time.sleep(max(0.04, 0.12 - (time.time() - t0)))

    def _next_frame(self):
        if self.scene is not None:
            return self.scene.frame()
        ok, frame = self.capture.read()
        if not ok:
            # loop a video file back to the start
            try:
                self.capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self.capture.read()
            except Exception:
                return None
            if not ok:
                return None
        return frame

    def _preview(self, frame, result) -> bytes:
        img = frame.copy()
        for bx, by, bw, bh in result.get("boxes", []):
            cv2.rectangle(img, (bx - 2, by - 2), (bx + bw + 2, by + bh + 2),
                          (255, 255, 255), 1, cv2.LINE_AA)
            cv2.line(img, (bx - 2, by - 2), (bx + 10, by - 2), (255, 255, 255), 2)
        est = int(round(result["vehicles"] * getattr(self.counter, "calibration", 1.0)))
        label = f"{est} vehicles in view  |  {self.counter.name}"
        cv2.rectangle(img, (0, 0), (img.shape[1], 30), (250, 250, 250), -1)
        cv2.putText(img, label, (10, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55,
                    (32, 35, 40), 1, cv2.LINE_AA)
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 72])
        return buf.tobytes() if ok else b""

    def _push_reading(self) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        if self.samples:
            window = sorted(self.samples)
            # Median of the window ignores one-off detection spikes.
            raw = window[len(window) // 2]
        else:
            raw = self.detected
        count = int(round(raw * getattr(self.counter, "calibration", 1.0)))
        source = "camera" if self.source != "demo" else "demo"
        row = store.add_reading(self.segment_id, count, source)
        from .pipeline import after_reading  # local import avoids a cycle
        alerts = after_reading(self.segment_id)
        return row, alerts

    def push_now(self) -> dict[str, Any] | None:
        """Record a reading immediately from the live camera samples."""
        if not self.running:
            return None
        pushed = self._push_reading()
        self._last_push = time.time()
        if not pushed:
            return None
        row, alerts = pushed
        return {"reading": row, "alerts": alerts}

    # ---- info for the dashboard
    def info(self) -> dict[str, Any]:
        est = int(round(self.detected * getattr(self.counter, "calibration", 1.0)))
        cap = config.SEGMENTS_BY_ID.get(self.segment_id, {}).get("capacity", 24)
        remaining = None
        if self.running and self._last_push:
            remaining = max(0, int(round(config.READING_WINDOW_SECONDS - (time.time() - self._last_push))))
        return {
            "segment_id": self.segment_id,
            "source": self.source,
            "status": self.status,
            "running": self.running,
            "detected": self.detected,
            "method": self.counter.name,
            "estimate": est,
            "live_level": config.segment_level(est, cap),
            "next_reading_in": remaining,
            "video_name": Path(self.video_path).name if self.video_path else None,
            "started_at": self.started_at,
            "error": self.error,
            "confidence": "YOLO" if isinstance(self.counter, YoloCounter) else "OpenCV",
        }


def _open_capture(source: str, video_path: str | None):
    try:
        if source == "webcam":
            cap = cv2.VideoCapture(0)
        else:
            cap = cv2.VideoCapture(video_path or "")
        if not cap or not cap.isOpened():
            return None
        return cap
    except Exception:
        return None


def capabilities() -> dict[str, Any]:
    return {"opencv": HAS_CV, "yolo": HAS_YOLO}

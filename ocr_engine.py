"""OCR + dialogue grouping engine (your original logic, refactored for web use)."""
import base64
import re
from statistics import median

import cv2
import easyocr
import numpy as np

SCALE = 2.0

LINE_Y_OVERLAP = 0.45
LINE_X_GAP = 1.5
BUBBLE_Y_GAP = 1.6
BUBBLE_X_OVERLAP = 0.15

MIN_CONFIDENCE = 0.20
MIN_LETTERS = 2

_reader = None


def get_reader():
    """Load EasyOCR once, on first use (the model load takes a few seconds)."""
    global _reader
    if _reader is None:
        _reader = easyocr.Reader(["en"], gpu=False)
    return _reader


# ---------- preprocessing ----------
def preprocess_image(data: bytes):
    arr = np.frombuffer(data, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("Could not read this file as an image")
    if img.shape[0] * img.shape[1] > 40_000_000:
        raise ValueError("Image is too large (over 40 megapixels)")

    img = cv2.resize(img, None, fx=SCALE, fy=SCALE, interpolation=cv2.INTER_CUBIC)

    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(l)
    enhanced = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)

    blurred = cv2.GaussianBlur(enhanced, (0, 0), 1)
    sharpened = cv2.addWeighted(enhanced, 1.4, blurred, -0.4, 0)
    return img, sharpened


# ---------- geometry ----------
def box_info(bbox):
    pts = np.array(bbox)
    x1, x2 = float(pts[:, 0].min()), float(pts[:, 0].max())
    y1, y2 = float(pts[:, 1].min()), float(pts[:, 1].max())
    return {"x1": x1, "x2": x2, "y1": y1, "y2": y2, "w": x2 - x1, "h": y2 - y1}


def vertical_overlap(a, b):
    o = max(0, min(a["y2"], b["y2"]) - max(a["y1"], b["y1"]))
    return o / max(1, min(a["h"], b["h"]))


def horizontal_overlap(a, b):
    o = max(0, min(a["x2"], b["x2"]) - max(a["x1"], b["x1"]))
    return o / max(1, min(a["w"], b["w"]))


def vertical_gap(a, b):
    return max(0, max(a["y1"], b["y1"]) - min(a["y2"], b["y2"]))


def horizontal_gap(a, b):
    return max(0, max(a["x1"], b["x1"]) - min(a["x2"], b["x2"]))


# ---------- OCR ----------
def detect_text(img):
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    results = get_reader().readtext(
        rgb, paragraph=False, detail=1, decoder="greedy",
        text_threshold=0.65, low_text=0.35, link_threshold=0.35,
        canvas_size=2560, mag_ratio=1.5, add_margin=0.05,
        contrast_ths=0.1, adjust_contrast=0.5,
    )
    items = []
    for bbox, text, conf in results:
        text = text.strip()
        if not text or conf < MIN_CONFIDENCE:
            continue
        if len(re.findall(r"[A-Za-z]", text)) < MIN_LETTERS:
            continue
        items.append({"text": text, "confidence": float(conf), "box": box_info(bbox)})
    return items


# ---------- grouping ----------
def group_lines(items):
    items = sorted(items, key=lambda x: (x["box"]["y1"], x["box"]["x1"]))
    lines = []
    for item in items:
        best_line, best_score = None, -1
        for line in lines:
            box = line["box"]
            overlap = vertical_overlap(box, item["box"])
            gap = horizontal_gap(box, item["box"])
            avg_h = median([box["h"], item["box"]["h"]])
            if overlap >= LINE_Y_OVERLAP and gap <= avg_h * LINE_X_GAP and overlap > best_score:
                best_score, best_line = overlap, line
        if best_line is None:
            lines.append({"items": [item], "box": item["box"].copy()})
        else:
            best_line["items"].append(item)
            boxes = [it["box"] for it in best_line["items"]]
            x1 = min(b["x1"] for b in boxes); x2 = max(b["x2"] for b in boxes)
            y1 = min(b["y1"] for b in boxes); y2 = max(b["y2"] for b in boxes)
            best_line["box"] = {"x1": x1, "x2": x2, "y1": y1, "y2": y2, "w": x2 - x1, "h": y2 - y1}

    for line in lines:
        line["items"].sort(key=lambda x: x["box"]["x1"])
        line["text"] = " ".join(i["text"] for i in line["items"])
    return sorted(lines, key=lambda x: (x["box"]["y1"], x["box"]["x1"]))


def same_dialogue(a, b):
    A, B = a["box"], b["box"]
    gap = vertical_gap(A, B)
    avg_h = median([A["h"], B["h"]])
    if gap > avg_h * BUBBLE_Y_GAP:
        return False
    if horizontal_overlap(A, B) >= BUBBLE_X_OVERLAP:
        return True
    ca, cb = (A["x1"] + A["x2"]) / 2, (B["x1"] + B["x2"]) / 2
    return abs(ca - cb) <= max(A["w"], B["w"]) * 0.35


def group_dialogues(lines):
    dialogues = []
    for line in lines:
        best_group, best_dist = None, float("inf")
        for group in dialogues:
            for existing in group:
                if same_dialogue(existing, line):
                    d = vertical_gap(existing["box"], line["box"])
                    if d < best_dist:
                        best_dist, best_group = d, group
        if best_group is None:
            dialogues.append([line])
        else:
            best_group.append(line)
    dialogues.sort(key=lambda g: (min(x["box"]["y1"] for x in g), min(x["box"]["x1"] for x in g)))
    return dialogues


# ---------- cleanup ----------
def clean_text(text):
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([.,!?;:])", r"\1", text)
    text = re.sub(r"\s*'\s*", "'", text)
    return text.strip()


def debug_image_data_url(img, dialogues):
    debug = img.copy()
    for i, group in enumerate(dialogues, 1):
        boxes = [l["box"] for l in group]
        x1 = int(min(b["x1"] for b in boxes)); y1 = int(min(b["y1"] for b in boxes))
        x2 = int(max(b["x2"] for b in boxes)); y2 = int(max(b["y2"] for b in boxes))
        cv2.rectangle(debug, (x1, y1), (x2, y2), (0, 200, 0), 3)
        cv2.putText(debug, str(i), (x1, max(24, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 3)
    # Smaller JPEG so the browser loads it quickly
    h, w = debug.shape[:2]
    if w > 1400:
        debug = cv2.resize(debug, (1400, int(h * 1400 / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode('.jpg', debug, [cv2.IMWRITE_JPEG_QUALITY, 70])
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.tobytes()).decode()


# ---------- main entry ----------
def extract_dialogues(image_bytes: bytes, with_debug=True):
    """Return (dialogues, debug_data_url) for one page image."""
    _, enhanced = preprocess_image(image_bytes)
    items = detect_text(enhanced)
    groups = group_dialogues(group_lines(items))

    result, kept_groups = [], []
    for group in groups:
        group.sort(key=lambda x: (x["box"]["y1"], x["box"]["x1"]))
        text = clean_text(" ".join(l["text"] for l in group))
        if len(re.findall(r"[A-Za-z]", text)) < 3:
            continue
        result.append(text)
        kept_groups.append(group)

    debug = debug_image_data_url(enhanced, kept_groups) if with_debug else None
    return result, debug

"""Recognizes relics from a Sword x Staff collection screenshot.

Example:
    python import_relics_from_screenshot.py screenshot.png --element Light --output outputs/imported-relics.json

Detects relic cards along with their rarity from card background color
(Gold / Orange / Purple / Blue), matches icons using multiple signals
(BGR template, edges, interior color, and SIFT features), and saves
suggestions with alternative matches.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "outputs"


def _asset_path(environment: str, default: Path) -> Path:
    raw = os.environ.get(environment, "").strip()
    if not raw:
        return default
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


DATA_PATH = _asset_path("RELIC_DATA_PATH", OUTPUT_DIR / "relics.json")
CACHE_DIR = _asset_path("RELIC_ICON_CACHE_DIR", OUTPUT_DIR / "relic-icon-cache")
MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_PIXELS = 16_777_216
BASE_URL = "https://www.purrwikimania.com/assets/relics/{id}.webp"
QUALITIES = ("Gold", "Orange", "Purple", "Blue")
SLOT_NORM = 120

# Shared thresholds and tuning values. Keep the numbers unchanged: the
# regression fixtures compare the complete importer output.
DEFAULT_MINIMUM_SCORE = 34.0
ICON_DOWNLOAD_TIMEOUT = 20
ICON_DOWNLOAD_WORKERS = 8
CANDIDATE_MAX_POOL = None  # None = match every series

NMS_IOU_THRESHOLD = 0.40
ROW_GROUP_RATIO = 0.55
BOTTOM_ROW_HEIGHT_RATIO = 0.95
# A card box taller than this multiple of the median card height was inflated
# by a rarity glow, so its star strip sits higher than the default one.
OVERSIZED_CARD_RATIO = 1.15
# A detected box narrower than this fraction of the median card width is not a
# real card (e.g. a patch of background at the screenshot edge). Left in, it
# creates a phantom grid column and an extra empty slot in every row.
MIN_CARD_WIDTH_RATIO = 0.85
# Real cards (even with a glow merged in) fill >= ~0.48 of their contour's
# bounding rectangle. Sparse background streaks and section headers
# (e.g. the "Epic" divider) fill ~0.3-0.35 and must not become cards.
MIN_CONTOUR_FILL = 0.40

REFERENCE_WIDTH = 986
REFERENCE_HEIGHT = 1760
FALLBACK_CARD_SIZE = 165

COARSE_ICON_SIZES = (56, 72, 88)
SHORTLIST_LIMIT = 24
# Candidate pre-screening (coarse stage of score_candidates and the rescue pass) is done on
# images shrunk by this factor: matchTemplate cost grows with image and template area, so
# 0.5 is ~4x cheaper per call. Only the ranking that picks the shortlist uses it; every
# shortlisted icon still gets the full-resolution _fine_score, so reported scores are exact.
# Set RELIC_PRESCREEN_SCALE=1 to pre-screen at full resolution (original behaviour).
PRESCREEN_SCALE = float(os.environ.get("RELIC_PRESCREEN_SCALE", "0.5"))
# The reduced-resolution ranking is a little noisier than the full-resolution one (on the
# regression fixtures the true icon was at worst 22nd of 24 slots), so the shortlist is
# wider in that mode. Full-resolution mode keeps the original SHORTLIST_LIMIT.
PRESCREEN_SHORTLIST_LIMIT = int(os.environ.get("RELIC_PRESCREEN_SHORTLIST", "32"))


def _shortlist_limit() -> int:
    return SHORTLIST_LIMIT if PRESCREEN_SCALE >= 1.0 else max(SHORTLIST_LIMIT, PRESCREEN_SHORTLIST_LIMIT)
FINE_ICON_SIZES = (44, 56, 68, 76, 86, 96, 106)
MATCH_BGR_WEIGHT = 0.46
MATCH_EDGE_WEIGHT = 0.32
MATCH_COLOR_WEIGHT = 0.22
MATCH_SCORE_WEIGHT = 0.88
SIFT_SCORE_WEIGHT = 0.12
# Saturation floor for the low-saturation ('colorful_all') vote tier of
# classify_quality. Real card borders are clearly saturated (median saturation
# ~73 for Blue and ~80 for Purple), while the pale rarity glow around an Epic
# card sits at saturation 42-44 with a blue-ish hue (~112). Counting those glow
# pixels as plain votes let a glow-filled border strip outvote the real purple
# border and misclassify an Epic card as Blue, so each vote in the low tier is
# weighted by (saturation - VOTE_SAT_FLOOR). The high tier (sat >= 80) and every
# regression fixture are unaffected.
VOTE_SAT_FLOOR = 45.0
SIFT_RATIO = 0.75
SIFT_FEATURE_CAP = 16
# Rescue pass for weak slots. The match peak is only a few percent wide, so the
# fixed pixel sizes above can miss it; the icon can also sit off-centre and be cut by the normal
# icon crop. Slots whose best score is below RESCUE_CHECK_BELOW_SCORE are
# re-scored on a larger crop at sizes relative to each icon. The rescue result
# is used when the best score is below RESCUE_BELOW_SCORE (every fixture slot is
# above it) or when it picks a different relic with a clear margin.
RESCUE_BELOW_SCORE = 40.0
RESCUE_CHECK_BELOW_SCORE = 55.0
RESCUE_MARGIN = 10.0
RESCUE_CROP_SCALE = 1.3
# Icons are drawn at 0.96-1.19 of their file size in screenshot pixels. This is
# independent of the crop size, which a glow-inflated card box can change.
RESCUE_SCREEN_SCALES = (0.9625, 1.0, 1.0375, 1.075, 1.1125, 1.15, 1.1875)

Box = tuple[int, int, int, int]
Ranking = list[tuple[float, dict]]


@dataclass
class RecognitionResult:
    relics: list[dict]
    empty_slot_numbers: list[int]
    slots: list[dict]
    slot_layout: list[list[int]]
    detection_mode: str
    warnings: list[str]
    bottom_row_slots: list[int]

# Fallback grid layout for a 986x1760 reference screenshot (used only when
# automatic card detection finds no tiles).
FALLBACK_SLOTS = [
    (150, 455), (387, 455), (625, 455), (852, 455),
    (176, 875), (389, 875),
    (176, 1145), (389, 1145), (620, 1145), (846, 1145),
]


def _odd_kernel(value: float, minimum: int) -> np.ndarray:
    """Returns a square morphological kernel with an odd side length."""
    size = max(minimum, round(value)) | 1
    return np.ones((size, size), dtype=np.uint8)


def _box_center_x(box: Box) -> float:
    x, _, width, _ = box
    return x + width / 2


def _box_center_y(box: Box) -> float:
    _, y, _, height = box
    return y + height / 2


def _group_into_rows(items: list[dict], median_height: float) -> list[list[dict]]:
    """Groups cards into rows, then sorts every row left-to-right."""
    ordered = sorted(items, key=lambda item: _box_center_y(item["box"]))
    rows: list[list[dict]] = []
    for item in ordered:
        center_y = _box_center_y(item["box"])
        previous_y = _box_center_y(rows[-1][0]["box"]) if rows else None
        if previous_y is None or abs(center_y - previous_y) > median_height * ROW_GROUP_RATIO:
            rows.append([item])
        else:
            rows[-1].append(item)
    for row in rows:
        row.sort(key=lambda item: item["box"][0])
    return rows


def _make_card(
    box: Box,
    quality: str,
    quality_confidence: float,
    stars: int,
    icon_crop: np.ndarray,
) -> dict:
    return {
        "box": box,
        "quality": quality,
        "quality_confidence": quality_confidence,
        "stars": stars,
        "icon_crop": icon_crop,
    }


def _icon_path(relic_id: int) -> Path:
    return CACHE_DIR / f"{relic_id}.webp"


def _has_icon(relic_id: int) -> bool:
    path = _icon_path(relic_id)
    return path.is_file() and path.stat().st_size > 0


def download_icon(relic_id: int) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _icon_path(relic_id)
    if _has_icon(relic_id):
        return path
    request = Request(BASE_URL.format(id=relic_id), headers={"User-Agent": "RelicScreenshotImporter/2.0"})
    with urlopen(request, timeout=ICON_DOWNLOAD_TIMEOUT) as response:
        data = response.read()
    if not data:
        raise ValueError(f"Empty icon response for relic {relic_id}")
    temporary = path.with_suffix(".webp.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)
    return path


def validate_image_dimensions(path: Path) -> tuple[int, int]:
    """Checks image dimensions from the header before OpenCV decodes the bitmap."""
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError as error:  # pragma: no cover - Pillow is a declared dependency
        raise ValueError("Image validation is unavailable.") from error
    try:
        with Image.open(path) as image:
            width, height = image.size
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as error:
        raise ValueError("Unable to read image file.") from error
    if width <= 0 or height <= 0:
        raise ValueError("Image has invalid dimensions.")
    if width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION:
        raise ValueError(f"Image dimensions {width}x{height} exceed the {MAX_IMAGE_DIMENSION}px limit.")
    if width * height > MAX_IMAGE_PIXELS:
        raise ValueError(f"Image has too many pixels ({width * height:,}; maximum {MAX_IMAGE_PIXELS:,}).")
    return width, height


def prefetch_icons(relic_ids: list[int]) -> dict[int, Path]:
    missing = [relic_id for relic_id in relic_ids if not _has_icon(relic_id)]
    if missing:
        with ThreadPoolExecutor(max_workers=ICON_DOWNLOAD_WORKERS) as pool:
            futures = {pool.submit(_safe_download, relic_id): relic_id for relic_id in missing}
            for future in as_completed(futures):
                if not future.result():
                    print(f"Warning: could not download icon {futures[future]}", file=sys.stderr)
    return {relic_id: _icon_path(relic_id) for relic_id in relic_ids if _has_icon(relic_id)}


def _safe_download(relic_id: int) -> bool:
    try:
        download_icon(relic_id)
        return True
    except Exception as error:
        print(f"Warning: failed to download icon {relic_id}: {error}", file=sys.stderr)
        return False


def classify_quality(card_bgr: np.ndarray) -> tuple[str | None, float]:
    """Detects card rarity solely from the border/background color outside the icon."""
    h, w = card_bgr.shape[:2]
    if h < 16 or w < 16:
        return None, 0.0

    # Extract the card border strip, ignoring the center occupied by the icon.
    border_mask = np.ones((h, w), dtype=bool)
    y1, y2 = round(h * 0.18), round(h * 0.78)
    x1, x2 = round(w * 0.16), round(w * 0.84)
    border_mask[y1:y2, x1:x2] = False

    hsv = cv2.cvtColor(card_bgr, cv2.COLOR_BGR2HSV)
    bhsv = hsv[border_mask]
    bbgr = card_bgr[border_mask].astype(np.float32)

    hue = bhsv[:, 0]
    sat = bhsv[:, 1]
    val = bhsv[:, 2]
    colorful_all = (sat >= 42) & (val >= 65)
    colorful_high = (sat >= 80) & (val >= 65)
    if int(np.count_nonzero(colorful_high)) >= max(100, int(0.04 * len(hue))):
        colorful = colorful_high
    else:
        colorful = colorful_all
    total_pixels = len(hue)
    colorful_count = int(np.count_nonzero(colorful))
    if total_pixels == 0 or colorful_count / total_pixels < 0.04:
        return None, 0.0

    ch = hue[colorful]
    csat = sat[colorful].astype(np.float32)
    cb = bbgr[colorful, 0]
    cg = bbgr[colorful, 1]
    cr = bbgr[colorful, 2]

    # Low-saturation tier: weight every vote by (saturation - VOTE_SAT_FLOOR)
    # so a pale rarity glow (sat 42-44) cannot outvote the real card border.
    weight = np.maximum(0.0, csat - VOTE_SAT_FLOOR) if colorful is colorful_all else np.ones(len(ch), dtype=np.float32)
    total_weight = float(weight.sum())
    if total_weight <= 0.0:
        return None, 0.0

    blue_sel = (ch >= 90) & (ch <= 124)
    purple_sel = (ch >= 125) & (ch <= 165)
    warm = (ch <= 40) | (ch >= 166)
    warm_h = ch[warm]
    warm_w = weight[warm]
    warm_r = cr[warm]
    warm_g = cg[warm]
    warm_b = cb[warm]
    denom = np.maximum(1.0, warm_r - warm_b)
    gb_ratio = (warm_g - warm_b) / denom

    gold_mask = (warm_h >= 19) & (warm_h <= 40) & (gb_ratio >= 0.62) & ((warm_g - warm_b) > 20)
    orange_mask = ((warm_h <= 18) | (warm_h >= 166) | ((warm_h <= 22) & (gb_ratio < 0.62))) & ~gold_mask

    votes = {
        "Gold": float(warm_w[gold_mask].sum()),
        "Orange": float(warm_w[orange_mask].sum()),
        "Purple": float(weight[purple_sel].sum()),
        "Blue": float(weight[blue_sel].sum()),
    }
    best_quality = max(votes, key=lambda quality: votes[quality])
    confidence = votes[best_quality] / max(1.0, total_weight)
    if confidence < 0.42:
        return None, 0.0
    return best_quality, confidence


def _count_star_blobs(
    color_mask: np.ndarray,
    dark_mask: np.ndarray,
    near_dark: np.ndarray,
    card_w: int,
    card_h: int,
    strip_h: int,
) -> list[tuple[float, int]]:
    fg = (color_mask & near_dark).astype(np.uint8) * 255
    if np.count_nonzero(fg) == 0:
        return []
    filled = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, _odd_kernel(card_w * 0.04, 3))
    # Dark outline separates adjacent star interiors so they do not merge.
    filled[dark_mask] = 0
    num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(filled)

    min_area = max(4, round(card_w * card_h * 0.0005))
    min_dim = max(3, round(min(card_w, card_h) * 0.03))
    max_h = max(8, round(card_h * 0.25))
    single_star_w = max(8.0, card_w * 0.145)
    blobs: list[tuple[float, int]] = []
    for label in range(1, num_labels):
        area = int(stats[label, cv2.CC_STAT_AREA])
        bw = int(stats[label, cv2.CC_STAT_WIDTH])
        bh = int(stats[label, cv2.CC_STAT_HEIGHT])
        cy = float(centroids[label][1])
        if area < min_area or bw < min_dim or bh < min_dim or bh > max_h or cy < strip_h * 0.05:
            continue
        if bw > card_w * 0.23:
            count = max(1, min(6, round(bw / single_star_w)))
            left = float(stats[label, cv2.CC_STAT_LEFT])
            for idx in range(count):
                blobs.append((left + (idx + 0.5) * (bw / count), round(area / count)))
        else:
            blobs.append((float(centroids[label][0]), area))

    # Stars are arranged in a single horizontal row; fragments at a similar X belong to the same star.
    blobs.sort(key=lambda item: item[0])
    merged: list[tuple[float, int]] = []
    min_dx = card_w * 0.09
    for cx, area in blobs:
        if merged and abs(cx - merged[-1][0]) < min_dx:
            prev_cx, prev_area = merged[-1]
            total_area = prev_area + area
            merged[-1] = ((prev_cx * prev_area + cx * area) / total_area, total_area)
        else:
            merged.append((cx, area))
    return merged


def _star_blobs(
    card_bgr: np.ndarray, card_height: int | None = None
) -> tuple[list, list, list, int] | None:
    """Returns (cyan, yellow, purple, strip_width) star blobs, or None without dark outlines."""
    h, w = card_bgr.shape[:2]
    ch = card_height if card_height is not None else h
    y1 = min(h, round(ch * 0.84))
    y2 = min(h, round(ch * 1.05))
    x1, x2 = round(w * 0.08), round(w * 0.92)
    strip = card_bgr[y1:y2, x1:x2]
    if strip.size == 0 or strip.shape[0] < 6 or strip.shape[1] < 12:
        return None

    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    val = hsv[:, :, 2]
    bg_val = float(np.percentile(val.astype(np.float32), 75))

    # Every star has a distinct dark outline (low V), unlike the empty card frame.
    dark_mask = (val < 180) & ((bg_val - val) >= 30)
    if np.count_nonzero(dark_mask) < 6:
        return None
    near_dark = cv2.dilate(dark_mask.astype(np.uint8), _odd_kernel(w * 0.03, 3)) > 0

    yellow_mask = (hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] >= 60) & (val >= 170)
    cyan_mask = (hsv[:, :, 0] >= 84) & (hsv[:, :, 0] <= 116) & (hsv[:, :, 1] >= 75) & (val >= 155)
    purple_mask = (hsv[:, :, 0] >= 125) & (hsv[:, :, 0] <= 165) & (hsv[:, :, 1] >= 75) & (val >= 155)

    cyan_blobs = _count_star_blobs(cyan_mask, dark_mask, near_dark, w, ch, strip.shape[0])
    yellow_blobs = _count_star_blobs(yellow_mask, dark_mask, near_dark, w, ch, strip.shape[0])
    purple_blobs = _count_star_blobs(purple_mask, dark_mask, near_dark, w, ch, strip.shape[0])

    # The purple rarity glow behind a card leaks purple blobs into the strip.
    # Purple has the highest priority below, so it would outrank real yellow
    # stars. A glow is always much smaller in total area than the stars, so
    # purple only counts when it covers at least as much area as yellow.
    if sum(area for _, area in purple_blobs) < sum(area for _, area in yellow_blobs):
        purple_blobs = []
    return cyan_blobs, yellow_blobs, purple_blobs, strip.shape[1]


def estimate_stars(card_bgr: np.ndarray, card_height: int | None = None) -> int:
    """Estimates the star count (0-6) along the bottom strip of a card."""
    blobs = _star_blobs(card_bgr, card_height)
    if blobs is None:
        return 0
    cyan_blobs, yellow_blobs, purple_blobs, strip_width = blobs

    # 6th star (Awakened): either a single centered cyan emblem or 6 separate stars.
    if len(cyan_blobs) == 1 and not yellow_blobs and not purple_blobs:
        if 0.35 <= cyan_blobs[0][0] / strip_width <= 0.65:
            return 6
    if len(yellow_blobs) >= 6 or len(purple_blobs) >= 6:
        return 6
    if purple_blobs:
        return min(5, len(purple_blobs))
    if yellow_blobs:
        return min(5, len(yellow_blobs))
    if cyan_blobs:
        return 6
    return 0


def _split_axis(projection: np.ndarray, start: int, length: int, count: int) -> list[tuple[int, int]]:
    if count <= 1:
        return [(start, length)]
    cuts = [0]
    step = length / count
    for index in range(1, count):
        center = round(index * step)
        lo = max(cuts[-1] + 10, round(center - step * 0.2))
        hi = min(length - 10, round(center + step * 0.2))
        cut = lo + int(np.argmin(projection[lo:hi])) if hi > lo else center
        cuts.append(cut)
    cuts.append(length)
    return [(start + cuts[i], cuts[i + 1] - cuts[i]) for i in range(count)]


def _iou(box_a: tuple[int, int, int, int], box_b: tuple[int, int, int, int]) -> float:
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    ix1, iy1 = max(ax, bx), max(ay, by)
    ix2, iy2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = aw * ah + bw * bh - inter
    return inter / max(1, union)


def detect_cards(screenshot: np.ndarray) -> list[dict]:
    """Automatically detects relic cards and their rarity from the screenshot."""
    h_img, w_img = screenshot.shape[:2]
    hsv = cv2.cvtColor(screenshot, cv2.COLOR_BGR2HSV)
    hue, sat, val = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]

    mask: np.ndarray = (
        (sat >= 42)
        & (val >= 65)
        & ((hue <= 40) | ((hue >= 90) & (hue <= 165)) | (hue >= 166))
    ).astype(np.uint8) * 255

    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _odd_kernel(w_img * 0.016, 5))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _odd_kernel(w_img * 0.007, 3))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_w, max_w = w_img * 0.13, w_img * 0.30
    min_h, max_h = w_img * 0.13, w_img * 0.40
    ideal_w, ideal_h = w_img * 0.215, w_img * 0.235
    # Two vertically stacked cards can merge into one contour just under max_h,
    # so contours taller than 1.5 ideal cards are split into rows.
    split_h = min(max_h, ideal_h * 1.5)

    raw_boxes: list[tuple[int, int, int, int]] = []
    for contour in contours:
        x, y, bw, bh = cv2.boundingRect(contour)
        if bw < min_w or bh < min_h:
            continue
        if cv2.contourArea(contour) / (bw * bh) < MIN_CONTOUR_FILL:
            continue
        n_cols = max(1, min(4, round(bw / ideal_w))) if bw > max_w else 1
        n_rows = max(1, round(bh / ideal_h)) if bh > split_h else 1
        sub_mask = mask[y: y + bh, x: x + bw]
        col_proj = np.sum(sub_mask > 0, axis=0)
        for sx, sw in _split_axis(col_proj, x, bw, n_cols):
            row_proj = np.sum(mask[y: y + bh, sx: sx + sw] > 0, axis=1)
            for sy, sh in _split_axis(row_proj, y, bh, n_rows):
                if min_w <= sw <= max_w and min_h <= sh <= max_h:
                    raw_boxes.append((sx, sy, sw, sh))

    detected: list[dict] = []
    for x, y, bw, bh in raw_boxes:
        pad = round(min(bw, bh) * 0.05)
        cx1, cy1 = max(0, x - pad), max(0, y - pad)
        cx2, cy2 = min(w_img, x + bw + pad), min(h_img, y + bh + pad)
        card_crop = screenshot[cy1:cy2, cx1:cx2]
        box_crop = screenshot[y: y + bh, x: x + bw]
        quality, quality_confidence = classify_quality(box_crop)
        if quality is None:
            continue

        # Crop the icon area (upper/middle part of the card, excluding the star strip)
        default_icon_cy = y + round(bh * 0.43)
        icon_cy = default_icon_cy
        icon_cx = x + bw // 2

        # Refine the icon centre using the card's edge structure so that cards
        # whose contour bounding box is skewed by shadows/glows still crop the
        # actual icon.
        gray_crop = cv2.cvtColor(card_crop, cv2.COLOR_BGR2GRAY)
        edges_crop = cv2.Canny(gray_crop, 50, 150)
        col_proj = edges_crop.sum(axis=0)
        row_proj = edges_crop.sum(axis=1)
        threshold_x = max(1000, int(col_proj.max() * 0.1)) if col_proj.size else 0
        threshold_y = max(1000, int(row_proj.max() * 0.1)) if row_proj.size else 0
        xs = np.where(col_proj >= threshold_x)[0]
        ys = np.where(row_proj >= threshold_y)[0]
        if xs.size >= 5:
            icon_cx = x + int((xs.min() + xs.max()) / 2)
        if ys.size >= 5:
            centre_y = int((ys.min() + ys.max()) / 2)
            if 0.25 * bh <= centre_y <= 0.75 * bh:
                icon_cy = y + centre_y
            else:
                icon_cy = default_icon_cy
        else:
            icon_cy = default_icon_cy

        icon_size = round(min(bw, bh) * 0.86)
        ix1, iy1 = max(0, icon_cx - icon_size // 2), max(0, icon_cy - icon_size // 2)
        ix2, iy2 = min(w_img, ix1 + icon_size), min(h_img, iy1 + icon_size)
        icon_crop = screenshot[iy1:iy2, ix1:ix2]
        if icon_crop.size == 0:
            continue

        star_crop = screenshot[y: min(h_img, y + round(bh * 1.05)), x: x + bw]
        card = _make_card(
            (x, y, bw, bh),
            quality,
            quality_confidence,
            estimate_stars(star_crop, card_height=bh),
            icon_crop,
        )
        card["icon_region"] = (icon_cx, icon_cy, icon_size)
        detected.append(card)

    # NMS to remove overlapping detections
    detected.sort(key=lambda item: (item["quality_confidence"], item["box"][2] * item["box"][3]), reverse=True)
    kept: list[dict] = []
    for item in detected:
        if any(_iou(item["box"], other["box"]) > NMS_IOU_THRESHOLD for other in kept):
            continue
        kept.append(item)

    if not kept:
        return []

    median_width = float(np.median([item["box"][2] for item in kept]))
    kept = [item for item in kept if item["box"][2] >= median_width * MIN_CARD_WIDTH_RATIO]

    median_height = float(np.median([item["box"][3] for item in kept]))

    # Cards whose box was inflated by a glow have their star strip higher than
    # the default position. When the default strip found no yellow star (empty,
    # or only the glow), re-measure from the top of the box using the typical
    # card height and keep the higher count. The box top can sit far above the
    # actual card (a glow merges into the contour), so the re-measure starts
    # from the row's normal card top when one is available.
    rows = _group_into_rows(kept, median_height)
    for row in rows:
        normal_tops = [card["box"][1] for card in row if card["box"][3] <= median_height * OVERSIZED_CARD_RATIO]
        row_top = float(np.median(normal_tops)) if normal_tops else None
        for card in row:
            x, y, bw, bh = card["box"]
            if bh <= median_height * OVERSIZED_CARD_RATIO:
                continue
            default_crop = screenshot[y: min(h_img, y + round(bh * 1.05)), x: x + bw]
            default_blobs = _star_blobs(default_crop, bh)
            if default_blobs is not None and default_blobs[1]:
                continue
            typical_height = round(median_height)
            if row_top is not None:
                y = int(round(row_top))
            star_crop = screenshot[y: min(h_img, y + round(typical_height * 1.05)), x: x + bw]
            card["stars"] = max(card["stars"], estimate_stars(star_crop, card_height=typical_height))

    return [card for row in rows for card in row]


def fallback_slots(screenshot: np.ndarray) -> list[dict]:
    """Fallback grid cropping using the reference layout with background color verification."""
    h_img, w_img = screenshot.shape[:2]
    scale_x, scale_y = w_img / REFERENCE_WIDTH, h_img / REFERENCE_HEIGHT
    size = round(FALLBACK_CARD_SIZE * min(scale_x, scale_y))
    cards: list[dict] = []
    for cx, cy in FALLBACK_SLOTS:
        x, y = round(cx * scale_x), round(cy * scale_y)
        x1, y1 = max(0, x - size // 2), max(0, y - size // 2)
        x2, y2 = min(w_img, x + size // 2), min(h_img, y + size // 2)
        crop = screenshot[y1:y2, x1:x2]
        if crop.size == 0:
            continue
        quality, quality_confidence = classify_quality(crop)
        if quality is None:
            continue
        card_h = round(size * 1.20)
        sx1, sx2 = max(0, x - card_h // 2), min(w_img, x + card_h // 2)
        sy1, sy2 = max(0, y - round(card_h * 0.43)), min(h_img, y + round(card_h * 0.62))
        star_crop = screenshot[sy1:sy2, sx1:sx2]
        cards.append(_make_card(
            (x1, y1, x2 - x1, y2 - y1),
            quality,
            quality_confidence,
            estimate_stars(star_crop, card_height=card_h),
            crop,
        ))
    return cards


def _cluster_centers(values: list[float], threshold: float) -> list[float]:
    clusters: list[list[float]] = []
    for value in sorted(values):
        if not clusters or value - clusters[-1][-1] > threshold:
            clusters.append([value])
        else:
            clusters[-1].append(value)
    return [float(np.mean(cluster)) for cluster in clusters]


def detect_slots(screenshot: np.ndarray) -> tuple[list[dict], str, list[list[int]]]:
    """Detects relic cards plus inferred empty grid slots."""
    relic_cards = detect_cards(screenshot)
    detection_mode = "auto"
    if not relic_cards:
        relic_cards = fallback_slots(screenshot)
        detection_mode = "fallback"

    for card in relic_cards:
        card.setdefault("empty", False)

    if not relic_cards:
        return [], detection_mode, []

    widths = [card["box"][2] for card in relic_cards]
    heights = [card["box"][3] for card in relic_cards]
    median_width = float(np.median(widths))
    median_height = float(np.median(heights))

    rows = _group_into_rows(relic_cards, median_height)

    centers_x = [_box_center_x(card["box"]) for card in relic_cards]
    threshold = max(40.0, median_width * 0.5)
    column_centers = _cluster_centers(centers_x, threshold)

    slots: list[dict] = []
    layout: list[list[int]] = []
    slot_number = 0
    for row_sorted in rows:
        by_column: dict[int, dict] = {}
        for card in row_sorted:
            center_x = _box_center_x(card["box"])
            column_index = int(np.argmin([abs(center_x - center) for center in column_centers]))
            by_column[column_index] = card

        top = min(card["box"][1] for card in row_sorted)
        row_slot_numbers: list[int] = []
        for column_index, center_x in enumerate(column_centers):
            slot_number += 1
            if column_index in by_column:
                card = by_column[column_index]
                card["empty"] = False
                card["slot"] = slot_number
                slots.append(card)
            else:
                empty_card = {
                    "box": (
                        int(round(center_x - median_width / 2)),
                        int(top),
                        int(round(median_width)),
                        int(round(median_height)),
                    ),
                    "quality": None,
                    "quality_confidence": 0.0,
                    "stars": 0,
                    "icon_crop": None,
                    "empty": True,
                    "slot": slot_number,
                }
                slots.append(empty_card)
            row_slot_numbers.append(slot_number)
        layout.append(row_slot_numbers)

    return slots, detection_mode, layout


def gradient_magnitude(gray: np.ndarray) -> np.ndarray:
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    return cv2.magnitude(gx, gy)


def prepare_slot_features(icon_crop: np.ndarray, sift: Any) -> dict:
    slot_bgr = cv2.resize(icon_crop, (SLOT_NORM, SLOT_NORM), interpolation=cv2.INTER_AREA)
    slot_gray = cv2.cvtColor(slot_bgr, cv2.COLOR_BGR2GRAY)
    slot_grad = gradient_magnitude(slot_gray)
    slot_hsv = cv2.cvtColor(slot_bgr, cv2.COLOR_BGR2HSV)
    _, slot_desc = sift.detectAndCompute(slot_gray, None)
    return {
        "bgr": slot_bgr,
        "gray": slot_gray,
        "grad": slot_grad,
        "hsv": slot_hsv,
        "sift_desc": slot_desc,
    }


# Decoded icons and their SIFT descriptors never change within one recognition run,
# so they are decoded / computed once per process and reused across all slots of the
# screenshot. (The HTTP server starts a fresh recognizer process per request; this
# cache avoids repeating the work for every slot inside that run.) The caches are
# cleared when they grow past _ICON_CACHE_LIMIT to keep memory bounded.
_ICON_CACHE_LIMIT = 700
_ICON_CACHE: dict[tuple[str, int], np.ndarray] = {}
_ICON_SIFT_CACHE: dict[int, tuple[np.ndarray, np.ndarray | None]] = {}


def _load_icon(path: Path) -> np.ndarray | None:
    """cv2.imread(path, IMREAD_UNCHANGED) with a cache keyed by path and mtime."""
    try:
        key = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return None
    icon = _ICON_CACHE.get(key)
    if icon is None:
        icon = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if icon is None:
            return None
        if len(_ICON_CACHE) >= _ICON_CACHE_LIMIT:
            _ICON_CACHE.clear()
            _ICON_SIFT_CACHE.clear()
        _ICON_CACHE[key] = icon
    return icon


def _icon_sift_descriptors(icon: np.ndarray, sift: Any) -> np.ndarray | None:
    entry = _ICON_SIFT_CACHE.get(id(icon))
    if entry is not None and entry[0] is icon:
        return entry[1]
    icon_gray = cv2.cvtColor(icon[:, :, :3], cv2.COLOR_BGR2GRAY)
    icon_mask = icon[:, :, 3] if icon.shape[2] == 4 else None
    _, icon_desc = sift.detectAndCompute(icon_gray, icon_mask)
    _ICON_SIFT_CACHE[id(icon)] = (icon, icon_desc)  # keeps `icon` alive so id() stays unique
    return icon_desc


def _prescreen_features(slot_features: dict) -> dict:
    """Slot features shrunk by PRESCREEN_SCALE for the cheap pre-screening passes."""
    if PRESCREEN_SCALE >= 1.0:
        return slot_features
    gray = cv2.resize(slot_features["gray"], None, fx=PRESCREEN_SCALE, fy=PRESCREEN_SCALE, interpolation=cv2.INTER_AREA)
    return {
        "bgr": cv2.resize(slot_features["bgr"], None, fx=PRESCREEN_SCALE, fy=PRESCREEN_SCALE, interpolation=cv2.INTER_AREA),
        "grad": gradient_magnitude(gray),
    }


def _prescreen_size(size: int) -> int:
    return size if PRESCREEN_SCALE >= 1.0 else max(8, round(size * PRESCREEN_SCALE))


def _resize_icon(icon_bgra: np.ndarray, target_max: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    ih, iw = icon_bgra.shape[:2]
    scale = target_max / max(ih, iw)
    nw, nh = max(8, round(iw * scale)), max(8, round(ih * scale))
    resized = cv2.resize(icon_bgra, (nw, nh), interpolation=cv2.INTER_AREA)
    if resized.shape[2] == 4:
        alpha = resized[:, :, 3]
        bgr = resized[:, :, :3]
    else:
        alpha = np.full((nh, nw), 255, dtype=np.uint8)
        bgr = resized[:, :, :3]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    grad = gradient_magnitude(gray)
    return bgr, gray, grad, alpha


def _sanitize_template_response(response: np.ndarray) -> np.ndarray:
    # Same result as np.nan_to_num(response, nan=0.0, posinf=0.0, neginf=0.0), but in
    # place and without nan_to_num's per-call overhead (it was ~4% of the runtime).
    invalid = ~np.isfinite(response)
    if invalid.any():
        response[invalid] = 0.0
    return response


def _hist_correlation(patch_hsv: np.ndarray, template_hsv: np.ndarray, core_mask: np.ndarray) -> float:
    hist_patch = cv2.calcHist([patch_hsv], [0, 1], core_mask, [18, 8], [0, 180, 0, 256])
    hist_template = cv2.calcHist([template_hsv], [0, 1], core_mask, [18, 8], [0, 180, 0, 256])
    cv2.normalize(hist_patch, hist_patch)
    cv2.normalize(hist_template, hist_template)
    return max(0.0, float(cv2.compareHist(hist_patch, hist_template, cv2.HISTCMP_CORREL)))


def _template_match_at_scale(slot: dict, icon_bgra: np.ndarray, target_max: int) -> tuple[float, float, tuple[int, int], np.ndarray, np.ndarray]:
    bgr, _, grad, alpha = _resize_icon(icon_bgra, target_max)
    mask_bgr = (alpha > 140).astype(np.uint8) * 255
    mask_edge = (alpha > 80).astype(np.uint8) * 255
    if np.count_nonzero(mask_bgr) < 25:
        mask_bgr = (alpha > 40).astype(np.uint8) * 255

    res_bgr = cv2.matchTemplate(slot["bgr"], bgr, cv2.TM_CCOEFF_NORMED, mask=cv2.merge([mask_bgr, mask_bgr, mask_bgr]))
    res_bgr = _sanitize_template_response(res_bgr)
    _, bgr_val, _, bgr_loc = cv2.minMaxLoc(res_bgr)

    res_edge = cv2.matchTemplate(slot["grad"], grad, cv2.TM_CCOEFF_NORMED, mask=mask_edge)
    res_edge = _sanitize_template_response(res_edge)
    _, edge_val, _, _ = cv2.minMaxLoc(res_edge)

    return float(max(0.0, bgr_val)), float(max(0.0, edge_val)), (int(bgr_loc[0]), int(bgr_loc[1])), bgr, alpha


def _fine_score(
    slot_features: dict,
    icon: np.ndarray,
    sizes: tuple[int, ...] | list[int],
    sift: Any,
    matcher: Any,
) -> float:
    """Scores one icon against a slot: best template match over `sizes` plus a SIFT bonus."""
    best_score = 0.0
    for target_max in sizes:
        bgr_val, edge_val, loc, templ_bgr, alpha = _template_match_at_scale(slot_features, icon, target_max)
        th, tw = templ_bgr.shape[:2]
        lx, ly = loc
        patch_hsv = slot_features["hsv"][ly: ly + th, lx: lx + tw]
        templ_hsv = cv2.cvtColor(templ_bgr, cv2.COLOR_BGR2HSV)
        core_mask = (alpha > 165).astype(np.uint8) * 255
        color_corr = (
            _hist_correlation(patch_hsv, templ_hsv, core_mask)
            if np.count_nonzero(core_mask) >= 25 else 0.0
        )

        combined = MATCH_BGR_WEIGHT * bgr_val + MATCH_EDGE_WEIGHT * edge_val + MATCH_COLOR_WEIGHT * color_corr
        if combined > best_score:
            best_score = combined

    # SIFT bonus
    sift_norm = 0.0
    if slot_features["sift_desc"] is not None:
        icon_desc = _icon_sift_descriptors(icon, sift)
        if icon_desc is not None and len(icon_desc) >= 2:
            pairs = matcher.knnMatch(icon_desc, slot_features["sift_desc"], k=2)
            good = sum(1 for pair in pairs if len(pair) == 2 and pair[0].distance < SIFT_RATIO * pair[1].distance)
            sift_norm = min(good, SIFT_FEATURE_CAP) / SIFT_FEATURE_CAP

    return round(100.0 * (MATCH_SCORE_WEIGHT * best_score + SIFT_SCORE_WEIGHT * sift_norm), 1)


def score_candidates(slot_features: dict, candidates: list[dict], icon_paths: dict[int, Path], sift: Any, matcher: Any) -> Ranking:
    coarse_ranking: list[tuple[float, dict, np.ndarray]] = []
    coarse_features = _prescreen_features(slot_features)

    for relic in candidates:
        path = icon_paths.get(relic["id"])
        if not path:
            continue
        icon = _load_icon(path)
        if icon is None:
            continue
        coarse_scores = []
        for coarse_size in COARSE_ICON_SIZES:
            bgr_val, edge_val, _, _, _ = _template_match_at_scale(coarse_features, icon, _prescreen_size(coarse_size))
            coarse_scores.append(0.60 * bgr_val + 0.40 * edge_val)
        coarse = max(coarse_scores)
        coarse_ranking.append((coarse, relic, icon))

    coarse_ranking.sort(key=lambda item: item[0], reverse=True)
    shortlist = coarse_ranking[:_shortlist_limit()]

    final_ranking: Ranking = []
    for _, relic, icon in shortlist:
        final_ranking.append((_fine_score(slot_features, icon, FINE_ICON_SIZES, sift, matcher), relic))

    final_ranking.sort(key=lambda item: item[0], reverse=True)
    return final_ranking


def rescue_slot_features(screenshot: np.ndarray, slot: dict, sift: Any) -> tuple[dict, int]:
    """Slot features from a larger crop around the icon, plus the crop side in screenshot pixels."""
    region = slot.get("icon_region")
    if region is None:
        return prepare_slot_features(slot["icon_crop"], sift), slot["icon_crop"].shape[0]
    center_x, center_y, size = region
    side = round(size * RESCUE_CROP_SCALE)
    padded = cv2.copyMakeBorder(screenshot, side, side, side, side, cv2.BORDER_REPLICATE)
    left, top = center_x - side // 2 + side, center_y - side // 2 + side
    return prepare_slot_features(padded[top: top + side, left: left + side], sift), side


def rescue_candidates(
    slot_features: dict,
    candidates: list[dict],
    icon_paths: dict[int, Path],
    sift: Any,
    matcher: Any,
    crop_side: int = 150,
) -> Ranking:
    """Scores every candidate at sizes relative to its own icon (see RESCUE_SCREEN_SCALES)."""
    prescreened: list[tuple[float, dict, np.ndarray, list[int]]] = []
    prescreen_features = _prescreen_features(slot_features)
    for relic in candidates:
        path = icon_paths.get(relic["id"])
        icon = _load_icon(path) if path else None
        if icon is None:
            continue
        longest = max(icon.shape[:2])
        sizes = sorted({
            min(SLOT_NORM - 4, max(8, round(longest * scale * SLOT_NORM / crop_side)))
            for scale in RESCUE_SCREEN_SCALES
        })
        if PRESCREEN_SCALE >= 1.0:
            prescreen = 0.0  # no pre-screening: every candidate gets the full fine score
        else:
            prescreen = 0.0
            for size in sizes:
                bgr_val, edge_val, _, _, _ = _template_match_at_scale(prescreen_features, icon, _prescreen_size(size))
                prescreen = max(prescreen, 0.60 * bgr_val + 0.40 * edge_val)
        prescreened.append((prescreen, relic, icon, sizes))
    if PRESCREEN_SCALE < 1.0:
        prescreened.sort(key=lambda item: item[0], reverse=True)
        prescreened = prescreened[:_shortlist_limit()]

    ranking: Ranking = [
        (_fine_score(slot_features, icon, sizes, sift, matcher), relic)
        for _, relic, icon, sizes in prescreened
    ]
    ranking.sort(key=lambda item: item[0], reverse=True)
    return ranking


def merge_rankings(first: Ranking, second: Ranking) -> Ranking:
    """Keeps the better score for every relic present in either ranking."""
    best: dict[int, tuple[float, dict]] = {}
    for score, relic in first + second:
        key = int(relic["id"])
        if key not in best or score > best[key][0]:
            best[key] = (score, relic)
    return sorted(best.values(), key=lambda item: item[0], reverse=True)


def _worker_count(slot_count: int) -> int:
    """Threads used to score slots: RELIC_WORKERS if set, else the CPUs available (max 4)."""
    configured = os.environ.get("RELIC_WORKERS", "").strip()
    if configured.isdigit() and int(configured) > 0:
        wanted = int(configured)
    else:
        get_affinity = getattr(os, "sched_getaffinity", None)
        if get_affinity is not None:
            wanted = min(4, len(get_affinity(0)))
        else:
            wanted = min(4, os.cpu_count() or 1)
    return max(1, min(wanted, slot_count))


def _load_candidates(element: str) -> tuple[list[dict], dict[int, Path]]:
    relics = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    candidates = [
        relic for relic in relics
        if relic["element"] == element
        and (CANDIDATE_MAX_POOL is None or not relic["pool_id"] or int(relic["pool_id"]) <= CANDIDATE_MAX_POOL)
    ]
    icon_paths = prefetch_icons([int(r["id"]) for r in candidates])
    return candidates, icon_paths


def _score_slots(
    screenshot: np.ndarray,
    active_slots: list[dict],
    by_quality: dict[str, list[dict]],
    icon_paths: dict[int, Path],
    *,
    debug: bool = False,
) -> dict[int, tuple[dict, Ranking]]:
    """Scores every active slot in parallel and returns rankings keyed by slot number."""
    # SIFT / BFMatcher objects are not guaranteed to be thread-safe, so every worker
    # thread gets its own pair. cv2 releases the GIL inside matchTemplate / SIFT, so the
    # per-slot scoring below runs in parallel on multi-core machines. Each slot is scored
    # independently and deterministically, so the output does not depend on the number of
    # workers.
    thread_state = threading.local()

    def _thread_detectors() -> tuple[Any, Any]:
        if not hasattr(thread_state, "sift"):
            thread_state.sift = cv2.SIFT_create()  # type: ignore[attr-defined]
            thread_state.matcher = cv2.BFMatcher()
        return thread_state.sift, thread_state.matcher

    def _score_slot(slot: dict) -> tuple[dict, Ranking]:
        sift, matcher = _thread_detectors()
        quality = slot["quality"]
        slot_features = prepare_slot_features(slot["icon_crop"], sift)
        ranking = score_candidates(slot_features, by_quality.get(quality, []), icon_paths, sift, matcher)
        best_score = ranking[0][0] if ranking else 0.0
        if best_score < RESCUE_CHECK_BELOW_SCORE:
            rescue_features, crop_side = rescue_slot_features(screenshot, slot, sift)
            rescued = rescue_candidates(
                rescue_features, by_quality.get(quality, []), icon_paths, sift, matcher, crop_side
            )
            different_winner = bool(rescued and ranking) and int(rescued[0][1]["id"]) != int(ranking[0][1]["id"])
            if best_score < RESCUE_BELOW_SCORE or (different_winner and rescued[0][0] >= best_score + RESCUE_MARGIN):
                ranking = merge_rankings(ranking, rescued)
        return slot, ranking

    worker_count = _worker_count(len(active_slots))
    if worker_count > 1:
        with ThreadPoolExecutor(max_workers=worker_count) as pool:
            scored = list(pool.map(_score_slot, active_slots))
    else:
        scored = [_score_slot(slot) for slot in active_slots]

    slot_rankings: dict[int, tuple[dict, Ranking]] = {}
    for slot, ranking in scored:
        slot_rankings[slot["slot"]] = (slot, ranking)
        if debug:
            preview = ", ".join(f"{relic['name']} ({score})" for score, relic in ranking[:3])
            print(f"Slot {slot['slot']} [{slot['quality']}, ?{slot['stars']}]: {preview}")
    return slot_rankings


def _select_matches(slot_rankings: dict[int, tuple[dict, Ranking]], minimum_score: float) -> list[dict]:
    """Assigns unique relics starting from the highest-confidence matches."""
    found: list[dict] = []
    used: set[int] = set()
    order = sorted(
        slot_rankings,
        key=lambda slot_number: (slot_rankings[slot_number][1][0][0] if slot_rankings[slot_number][1] else 0.0),
        reverse=True,
    )
    for slot_number in order:
        slot, ranking = slot_rankings[slot_number]
        best = next(((score, relic) for score, relic in ranking if relic["id"] not in used), None)
        if not best or best[0] < minimum_score:
            continue
        score, relic = best
        used.add(relic["id"])
        alternatives = [
            {"id": alt["id"], "name": alt["name"], "quality": alt["quality"], "confidence": alt_score}
            for alt_score, alt in ranking[:5]
        ]
        found.append({
            "id": relic["id"],
            "stars": slot["stars"],
            "name": relic["name"],
            "quality": relic["quality"],
            "detected_quality": slot["quality"],
            "confidence": score,
            "slot": slot_number,
            "alternatives": alternatives,
        })
    found.sort(key=lambda item: item["slot"])
    return found


def _bottom_row_warnings(layout: list[list[int]], slots: list[dict], bottom_row_slots: list[int]) -> list[str]:
    warnings: list[str] = []
    if len(layout) > 1 and bottom_row_slots:
        slot_by_number = {slot["slot"]: slot for slot in slots}
        row_heights = [
            float(np.median([slot_by_number[slot]["box"][3] for slot in row]))
            for row in layout
        ]
        active = [slot["box"][3] for slot in slots if not slot.get("empty")]
        overall_height = float(np.median(active)) if active else 0.0
        bottom_height = row_heights[-1] if row_heights else 0.0
        if overall_height > 0 and bottom_height < BOTTOM_ROW_HEIGHT_RATIO * overall_height:
            warnings.append("Star counts for the bottom relic row may be inaccurate.")
    return warnings


def _build_slot_records(
    slots: list[dict],
    found_by_slot: dict[int, dict],
    bottom_row_slots: list[int],
    warnings: list[str],
) -> list[dict]:
    slot_records: list[dict] = []
    for slot in slots:
        slot_number = slot["slot"]
        # The warning applies to the whole bottom row, so it is checked per slot here.
        bottom_row_unreliable = bool(warnings)
        star_reliable = not (bottom_row_unreliable and slot_number in bottom_row_slots)
        if slot.get("empty"):
            slot_records.append({
                "slot": slot_number,
                "empty": True,
                "id": None,
                "name": None,
                "quality": None,
                "stars": 0,
                "confidence": None,
                "star_reliable": star_reliable,
            })
        else:
            matched = found_by_slot.get(slot_number)
            if matched:
                slot_records.append({
                    "slot": slot_number,
                    "empty": False,
                    "recognized": True,
                    "id": matched["id"],
                    "name": matched["name"],
                    "quality": matched["quality"],
                    "stars": matched["stars"],
                    "confidence": matched["confidence"],
                    "star_reliable": star_reliable,
                })
            else:
                slot_records.append({
                    "slot": slot_number,
                    "empty": False,
                    "recognized": False,
                    "id": None,
                    "name": None,
                    "quality": slot["quality"],
                    "stars": slot["stars"],
                    "confidence": None,
                    "star_reliable": star_reliable,
                })
    return slot_records


def _recognize_screenshot(
    screenshot_path: Path,
    element: str,
    minimum_score: float = DEFAULT_MINIMUM_SCORE,
    debug: bool = False,
) -> RecognitionResult:
    validate_image_dimensions(screenshot_path)
    screenshot = cv2.imread(str(screenshot_path), cv2.IMREAD_COLOR)
    if screenshot is None:
        raise ValueError("Unable to read image file.")

    candidates, icon_paths = _load_candidates(element)
    slots, detection_mode, layout = detect_slots(screenshot)
    by_quality = {q: [r for r in candidates if r["quality"] == q] for q in QUALITIES}

    active = [slot for slot in slots if not slot.get("empty")]
    empty = [slot for slot in slots if slot.get("empty")]
    print(
        f"Detected {len(active)} active cards and {len(empty)} empty slots "
        f"({detection_mode}) for element {element}?"
    )

    slot_rankings = _score_slots(screenshot, active, by_quality, icon_paths, debug=debug)
    found = _select_matches(slot_rankings, minimum_score)
    found_by_slot = {item["slot"]: item for item in found}
    empty_slot_numbers = [slot["slot"] for slot in empty]
    bottom_row_slots = list(layout[-1]) if layout else []
    warnings = _bottom_row_warnings(layout, slots, bottom_row_slots)
    slot_records = _build_slot_records(slots, found_by_slot, bottom_row_slots, warnings)
    return RecognitionResult(
        relics=found,
        empty_slot_numbers=empty_slot_numbers,
        slots=slot_records,
        slot_layout=layout,
        detection_mode=detection_mode,
        warnings=warnings,
        bottom_row_slots=bottom_row_slots,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Matches relics from a collection screenshot.")
    parser.add_argument("screenshot", type=Path, help="relic collection screenshot")
    parser.add_argument("--element", required=True, choices=["Light", "Dark", "Wind", "Water", "Fire"])
    parser.add_argument("--output", type=Path, default=Path("outputs/imported-relics.json"))
    parser.add_argument("--minimum-score", type=float, default=DEFAULT_MINIMUM_SCORE, help="minimum match confidence (0-100)")
    parser.add_argument("--debug", action="store_true", help="print top three matches for each slot")
    args = parser.parse_args()

    try:
        recognition = _recognize_screenshot(
            args.screenshot, args.element, args.minimum_score, args.debug
        )
    except ValueError as error:
        parser.error(str(error))

    result = {
        "relics": recognition.relics,
        "empty_slot_numbers": recognition.empty_slot_numbers,
        "slots": recognition.slots,
        "slot_layout": recognition.slot_layout,
        "warnings": recognition.warnings,
        "bottom_row_slots": recognition.bottom_row_slots if recognition.warnings else [],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"Recognized {len(recognition.relics)} relics and "
        f"{len(recognition.empty_slot_numbers)} empty slots. Saved: {args.output}"
    )


if __name__ == "__main__":
    main()

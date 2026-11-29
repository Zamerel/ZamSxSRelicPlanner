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
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np


DATA_PATH = Path("outputs/relics.json")
CACHE_DIR = Path("outputs/relic-icon-cache")
BASE_URL = "https://www.purrwikimania.com/assets/relics/{id}.webp"
QUALITIES = ("Gold", "Orange", "Purple", "Blue")
SLOT_NORM = 120

# Fallback grid layout for a 986x1760 reference screenshot (used only when
# automatic card detection finds no tiles).
FALLBACK_SLOTS = [
    (150, 455), (387, 455), (625, 455), (852, 455),
    (176, 875), (389, 875),
    (176, 1145), (389, 1145), (620, 1145), (846, 1145),
]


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
    with urlopen(request, timeout=20) as response:
        data = response.read()
    if not data:
        raise ValueError(f"Empty icon response for relic {relic_id}")
    temporary = path.with_suffix(".webp.tmp")
    temporary.write_bytes(data)
    temporary.replace(path)
    return path


def prefetch_icons(relic_ids: list[int]) -> dict[int, Path]:
    missing = [rid for rid in relic_ids if not _has_icon(rid)]
    if missing:
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(_safe_download, rid): rid for rid in missing}
            for future in as_completed(futures):
                if not future.result():
                    print(f"Warning: could not download icon {futures[future]}", file=sys.stderr)
    return {rid: _icon_path(rid) for rid in relic_ids if _has_icon(rid)}


def _safe_download(relic_id: int) -> bool:
    try:
        download_icon(relic_id)
        return True
    except Exception:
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
    cb = bbgr[colorful, 0]
    cg = bbgr[colorful, 1]
    cr = bbgr[colorful, 2]

    blue_votes = int(np.count_nonzero((ch >= 90) & (ch <= 124)))
    purple_votes = int(np.count_nonzero((ch >= 125) & (ch <= 165)))

    warm = (ch <= 40) | (ch >= 166)
    warm_h = ch[warm]
    warm_r = cr[warm]
    warm_g = cg[warm]
    warm_b = cb[warm]
    denom = np.maximum(1.0, warm_r - warm_b)
    gb_ratio = (warm_g - warm_b) / denom

    gold_mask = (warm_h >= 19) & (warm_h <= 40) & (gb_ratio >= 0.62) & ((warm_g - warm_b) > 20)
    orange_mask = ((warm_h <= 18) | (warm_h >= 166) | ((warm_h <= 22) & (gb_ratio < 0.62))) & ~gold_mask

    votes = {
        "Gold": int(np.count_nonzero(gold_mask)),
        "Orange": int(np.count_nonzero(orange_mask)),
        "Purple": purple_votes,
        "Blue": blue_votes,
    }
    best_quality = max(votes, key=votes.get)
    best_votes = votes[best_quality]
    confidence = best_votes / max(1, colorful_count)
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
    k_close = max(3, round(card_w * 0.04) | 1)
    filled = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((k_close, k_close), np.uint8))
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


def estimate_stars(card_bgr: np.ndarray, card_height: int | None = None) -> int:
    """Estimates the star count (0-6) along the bottom strip of a card."""
    h, w = card_bgr.shape[:2]
    ch = card_height if card_height is not None else h
    y1 = min(h, round(ch * 0.84))
    y2 = min(h, round(ch * 1.05))
    x1, x2 = round(w * 0.08), round(w * 0.92)
    strip = card_bgr[y1:y2, x1:x2]
    if strip.size == 0 or strip.shape[0] < 6 or strip.shape[1] < 12:
        return 0

    hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
    val = hsv[:, :, 2]
    bg_val = float(np.percentile(val, 75))

    # Every star has a distinct dark outline (low V), unlike the empty card frame.
    dark_mask = (val < 180) & ((bg_val - val) >= 30)
    if np.count_nonzero(dark_mask) < 6:
        dark_mask = np.zeros_like(dark_mask)
        near_dark = np.ones_like(dark_mask)
    else:
        k_near = max(3, round(w * 0.03) | 1)
        near_dark = cv2.dilate(dark_mask.astype(np.uint8), np.ones((k_near, k_near), np.uint8)) > 0

    yellow_mask = (hsv[:, :, 0] >= 14) & (hsv[:, :, 0] <= 38) & (hsv[:, :, 1] >= 60) & (val >= 170)
    cyan_mask = (hsv[:, :, 0] >= 84) & (hsv[:, :, 0] <= 116) & (hsv[:, :, 1] >= 75) & (val >= 155)
    purple_mask = (hsv[:, :, 0] >= 125) & (hsv[:, :, 0] <= 165) & (hsv[:, :, 1] >= 75) & (val >= 155)

    cyan_blobs = _count_star_blobs(cyan_mask, dark_mask, near_dark, w, ch, strip.shape[0])
    yellow_blobs = _count_star_blobs(yellow_mask, dark_mask, near_dark, w, ch, strip.shape[0])
    purple_blobs = _count_star_blobs(purple_mask, dark_mask, near_dark, w, ch, strip.shape[0])

    # 6th star (Awakened): either a single centered cyan emblem or 6 separate stars.
    if len(cyan_blobs) == 1 and not yellow_blobs and not purple_blobs:
        if 0.35 <= cyan_blobs[0][0] / strip.shape[1] <= 0.65:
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

    mask = (
        (sat >= 42)
        & (val >= 65)
        & ((hue <= 40) | ((hue >= 90) & (hue <= 165)) | (hue >= 166))
    ).astype(np.uint8) * 255

    k_close = max(5, round(w_img * 0.016)) | 1
    k_open = max(3, round(w_img * 0.007)) | 1
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((k_close, k_close), np.uint8))
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((k_open, k_open), np.uint8))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_w, max_w = w_img * 0.13, w_img * 0.30
    min_h, max_h = w_img * 0.13, w_img * 0.40
    ideal_w, ideal_h = w_img * 0.215, w_img * 0.235

    raw_boxes: list[tuple[int, int, int, int]] = []
    for contour in contours:
        x, y, bw, bh = cv2.boundingRect(contour)
        if bw < min_w or bh < min_h:
            continue
        n_cols = max(1, min(4, round(bw / ideal_w))) if bw > max_w else 1
        n_rows = max(1, round(bh / ideal_h)) if bh > max_h else 1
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
        quality, q_conf = classify_quality(box_crop)
        if quality is None:
            continue

        # Crop the icon area (upper/middle part of the card, excluding the star strip)
        icon_cy = y + round(bh * 0.43)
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
                icon_cy = y + round(bh * 0.43)
        else:
            icon_cy = y + round(bh * 0.43)

        icon_size = round(min(bw, bh) * 0.86)
        ix1, iy1 = max(0, icon_cx - icon_size // 2), max(0, icon_cy - icon_size // 2)
        ix2, iy2 = min(w_img, ix1 + icon_size), min(h_img, iy1 + icon_size)
        icon_crop = screenshot[iy1:iy2, ix1:ix2]
        if icon_crop.size == 0:
            continue

        star_crop = screenshot[y: min(h_img, y + round(bh * 1.05)), x: x + bw]
        detected.append({
            "box": (x, y, bw, bh),
            "quality": quality,
            "quality_confidence": q_conf,
            "stars": estimate_stars(star_crop, card_height=bh),
            "icon_crop": icon_crop,
        })

    # NMS to remove overlapping detections
    detected.sort(key=lambda item: (item["quality_confidence"], item["box"][2] * item["box"][3]), reverse=True)
    kept: list[dict] = []
    for item in detected:
        if any(_iou(item["box"], other["box"]) > 0.40 for other in kept):
            continue
        kept.append(item)

    if not kept:
        return []

    # Sort rows top-to-bottom, and within each row left-to-right
    median_h = float(np.median([item["box"][3] for item in kept]))
    kept.sort(key=lambda item: item["box"][1] + item["box"][3] / 2)
    rows: list[list[dict]] = []
    for item in kept:
        cy = item["box"][1] + item["box"][3] / 2
        if not rows or abs(cy - (rows[-1][0]["box"][1] + rows[-1][0]["box"][3] / 2)) > median_h * 0.55:
            rows.append([item])
        else:
            rows[-1].append(item)

    ordered: list[dict] = []
    for row in rows:
        row.sort(key=lambda item: item["box"][0])
        ordered.extend(row)
    return ordered


def fallback_slots(screenshot: np.ndarray) -> list[dict]:
    """Fallback grid cropping using the reference layout with background color verification."""
    h_img, w_img = screenshot.shape[:2]
    scale_x, scale_y = w_img / 986, h_img / 1760
    size = round(165 * min(scale_x, scale_y))
    cards: list[dict] = []
    for cx, cy in FALLBACK_SLOTS:
        x, y = round(cx * scale_x), round(cy * scale_y)
        x1, y1 = max(0, x - size // 2), max(0, y - size // 2)
        x2, y2 = min(w_img, x + size // 2), min(h_img, y + size // 2)
        crop = screenshot[y1:y2, x1:x2]
        if crop.size == 0:
            continue
        quality, q_conf = classify_quality(crop)
        if quality is None:
            continue
        card_h = round(size * 1.20)
        sx1, sx2 = max(0, x - card_h // 2), min(w_img, x + card_h // 2)
        sy1, sy2 = max(0, y - round(card_h * 0.43)), min(h_img, y + round(card_h * 0.62))
        star_crop = screenshot[sy1:sy2, sx1:sx2]
        cards.append({
            "box": (x1, y1, x2 - x1, y2 - y1),
            "quality": quality,
            "quality_confidence": q_conf,
            "stars": estimate_stars(star_crop, card_height=card_h),
            "icon_crop": crop,
        })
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

    ordered = sorted(relic_cards, key=lambda card: card["box"][1] + card["box"][3] / 2)
    rows: list[list[dict]] = []
    for card in ordered:
        center_y = card["box"][1] + card["box"][3] / 2
        if not rows or abs(center_y - (rows[-1][0]["box"][1] + rows[-1][0]["box"][3] / 2)) > median_height * 0.55:
            rows.append([card])
        else:
            rows[-1].append(card)

    centers_x = [card["box"][0] + card["box"][2] / 2 for card in relic_cards]
    threshold = max(40.0, median_width * 0.5)
    column_centers = _cluster_centers(centers_x, threshold)

    slots: list[dict] = []
    layout: list[list[int]] = []
    slot_number = 0
    for row in rows:
        row_sorted = sorted(row, key=lambda card: card["box"][0])
        by_column: dict[int, dict] = {}
        for card in row_sorted:
            center_x = card["box"][0] + card["box"][2] / 2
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


def prepare_slot_features(icon_crop: np.ndarray, sift: cv2.SIFT) -> dict:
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


def _template_match_at_scale(slot: dict, icon_bgra: np.ndarray, target_max: int) -> tuple[float, float, tuple[int, int], np.ndarray, np.ndarray]:
    bgr, _, grad, alpha = _resize_icon(icon_bgra, target_max)
    mask_bgr = (alpha > 140).astype(np.uint8) * 255
    mask_edge = (alpha > 80).astype(np.uint8) * 255
    if np.count_nonzero(mask_bgr) < 25:
        mask_bgr = (alpha > 40).astype(np.uint8) * 255

    res_bgr = cv2.matchTemplate(slot["bgr"], bgr, cv2.TM_CCOEFF_NORMED, mask=cv2.merge([mask_bgr, mask_bgr, mask_bgr]))
    res_bgr = np.nan_to_num(res_bgr, nan=0.0, posinf=0.0, neginf=0.0)
    _, bgr_val, _, bgr_loc = cv2.minMaxLoc(res_bgr)

    res_edge = cv2.matchTemplate(slot["grad"], grad, cv2.TM_CCOEFF_NORMED, mask=mask_edge)
    res_edge = np.nan_to_num(res_edge, nan=0.0, posinf=0.0, neginf=0.0)
    _, edge_val, _, _ = cv2.minMaxLoc(res_edge)

    return float(max(0.0, bgr_val)), float(max(0.0, edge_val)), bgr_loc, bgr, alpha


def score_candidates(slot_features: dict, candidates: list[dict], icon_paths: dict[int, Path], sift: cv2.SIFT, matcher: cv2.BFMatcher) -> list[tuple[float, dict]]:
    loaded: list[tuple[dict, np.ndarray]] = []
    coarse_ranking: list[tuple[float, dict, np.ndarray]] = []

    for relic in candidates:
        path = icon_paths.get(relic["id"])
        if not path:
            continue
        icon = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if icon is None:
            continue
        loaded.append((relic, icon))
        coarse_scores = []
        for coarse_size in (56, 88):
            bgr_val, edge_val, _, _, _ = _template_match_at_scale(slot_features, icon, coarse_size)
            coarse_scores.append(0.60 * bgr_val + 0.40 * edge_val)
        coarse = max(coarse_scores)
        coarse_ranking.append((coarse, relic, icon))

    coarse_ranking.sort(key=lambda item: item[0], reverse=True)
    shortlist = coarse_ranking[:24]

    final_ranking: list[tuple[float, dict]] = []
    for _, relic, icon in shortlist:
        best_score = 0.0
        for target_max in (44, 56, 68, 76, 86, 96, 106):
            bgr_val, edge_val, loc, templ_bgr, alpha = _template_match_at_scale(slot_features, icon, target_max)
            th, tw = templ_bgr.shape[:2]
            lx, ly = loc
            patch_hsv = slot_features["hsv"][ly: ly + th, lx: lx + tw]
            templ_hsv = cv2.cvtColor(templ_bgr, cv2.COLOR_BGR2HSV)
            core_mask = (alpha > 165).astype(np.uint8) * 255
            if np.count_nonzero(core_mask) >= 25:
                hist_patch = cv2.calcHist([patch_hsv], [0, 1], core_mask, [18, 8], [0, 180, 0, 256])
                hist_templ = cv2.calcHist([templ_hsv], [0, 1], core_mask, [18, 8], [0, 180, 0, 256])
                cv2.normalize(hist_patch, hist_patch)
                cv2.normalize(hist_templ, hist_templ)
                color_corr = max(0.0, float(cv2.compareHist(hist_patch, hist_templ, cv2.HISTCMP_CORREL)))
            else:
                color_corr = 0.0

            combined = 0.46 * bgr_val + 0.32 * edge_val + 0.22 * color_corr
            if combined > best_score:
                best_score = combined

        # SIFT bonus
        sift_norm = 0.0
        if slot_features["sift_desc"] is not None:
            icon_gray = cv2.cvtColor(icon[:, :, :3], cv2.COLOR_BGR2GRAY)
            icon_mask = icon[:, :, 3] if icon.shape[2] == 4 else None
            _, icon_desc = sift.detectAndCompute(icon_gray, icon_mask)
            if icon_desc is not None and len(icon_desc) >= 2:
                pairs = matcher.knnMatch(icon_desc, slot_features["sift_desc"], k=2)
                good = sum(1 for pair in pairs if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance)
                sift_norm = min(good, 16) / 16.0

        total_score = round(100.0 * (0.88 * best_score + 0.12 * sift_norm), 1)
        final_ranking.append((total_score, relic))

    final_ranking.sort(key=lambda item: item[0], reverse=True)
    return final_ranking


def _recognize_screenshot(screenshot_path: Path, element: str, minimum_score: float = 34.0, debug: bool = False):
    screenshot = cv2.imread(str(screenshot_path), cv2.IMREAD_COLOR)
    if screenshot is None:
        raise ValueError("Unable to read image file.")

    relics = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    candidates = [r for r in relics if r["element"] == element and (not r["pool_id"] or int(r["pool_id"]) <= 53)]
    icon_paths = prefetch_icons([int(r["id"]) for r in candidates])

    slots, detection_mode, layout = detect_slots(screenshot)

    sift = cv2.SIFT_create()
    matcher = cv2.BFMatcher()
    by_quality = {q: [r for r in candidates if r["quality"] == q] for q in QUALITIES}

    print(f"Detected {len([s for s in slots if not s.get('empty')])} active cards and {len([s for s in slots if s.get('empty')])} empty slots ({detection_mode}) for element {element}…")

    slot_rankings: dict[int, tuple[dict, list[tuple[float, dict]]]] = {}
    for slot in slots:
        if slot.get("empty"):
            continue
        quality = slot["quality"]
        slot_features = prepare_slot_features(slot["icon_crop"], sift)
        ranking = score_candidates(slot_features, by_quality.get(quality, []), icon_paths, sift, matcher)
        slot_rankings[slot["slot"]] = (slot, ranking)
        if debug:
            preview = ", ".join(f"{relic['name']} ({score})" for score, relic in ranking[:3])
            print(f"Slot {slot['slot']} [{quality}, ★{slot['stars']}]: {preview}")

    # Assign unique relics starting from the highest-confidence matches.
    found: list[dict] = []
    used: set[int] = set()
    order = sorted(
        slot_rankings,
        key=lambda slot_number: (slot_rankings[slot_number][1][0][0] if slot_rankings[slot_number][1] else 0.0),
        reverse=True,
    )
    for slot_number in order:
        slot, ranking = slot_rankings[slot_number]
        match = next(((score, relic) for score, relic in ranking if relic["id"] not in used), None)
        if not match or match[0] < minimum_score:
            continue
        score, relic = match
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
    found_by_slot = {item["slot"]: item for item in found}
    empty_slots = [slot["slot"] for slot in slots if slot.get("empty")]

    bottom_row_slots = list(layout[-1]) if layout else []
    slot_by_number = {slot["slot"]: slot for slot in slots}
    warnings: list[str] = []
    if len(layout) > 1 and bottom_row_slots:
        row_heights = [float(np.median([slot_by_number[slot]["box"][3] for slot in row])) for row in layout]
        overall_height = float(np.median([slot["box"][3] for slot in slots if not slot.get("empty")])) if any(not s.get("empty") for s in slots) else 0.0
        bottom_height = row_heights[-1] if row_heights else 0.0
        if overall_height > 0 and bottom_height < 0.95 * overall_height:
            warnings.append("Star counts for the bottom relic row may be inaccurate.")

    slot_records: list[dict] = []
    for slot in slots:
        slot_number = slot["slot"]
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
            match = found_by_slot.get(slot_number)
            if match:
                slot_records.append({
                    "slot": slot_number,
                    "empty": False,
                    "recognized": True,
                    "id": match["id"],
                    "name": match["name"],
                    "quality": match["quality"],
                    "stars": match["stars"],
                    "confidence": match["confidence"],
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

    return found, empty_slots, slot_records, layout, detection_mode, warnings, bottom_row_slots


def recognize_screenshot(screenshot_path: Path, element: str, minimum_score: float = 34.0, debug: bool = False) -> list[dict]:
    found, *_ = _recognize_screenshot(screenshot_path, element, minimum_score, debug)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Matches relics from a collection screenshot.")
    parser.add_argument("screenshot", type=Path, help="relic collection screenshot")
    parser.add_argument("--element", required=True, choices=["Light", "Dark", "Wind", "Water", "Fire"])
    parser.add_argument("--output", type=Path, default=Path("outputs/imported-relics.json"))
    parser.add_argument("--minimum-score", type=float, default=34.0, help="minimum match confidence (0-100)")
    parser.add_argument("--debug", action="store_true", help="print top three matches for each slot")
    args = parser.parse_args()

    try:
        found, empty_slots, slot_records, layout, _, warnings, bottom_row_slots = _recognize_screenshot(
            args.screenshot, args.element, args.minimum_score, args.debug
        )
    except ValueError as error:
        parser.error(str(error))

    result = {
        "relics": found,
        "empty_slots": empty_slots,
        "empty_slot_numbers": empty_slots,
        "empty_count": len(empty_slots),
        "empty": len(empty_slots),
        "slots": slot_records,
        "slot_map": slot_records,
        "slot_layout": layout,
        "warnings": warnings,
        "warning": warnings,
        "star_warnings": warnings,
        "bottom_row_slots": bottom_row_slots if warnings else [],
        "unreliable_star_slots": bottom_row_slots if warnings else [],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Recognized {len(found)} relics and {len(empty_slots)} empty slots. Saved: {args.output}")


if __name__ == "__main__":
    main()

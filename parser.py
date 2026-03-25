"""
OCR-based parser for Ultimate Racing 2D 2 race result screenshots.

Uses EasyOCR to extract text with bounding boxes, then groups items
into rows and assigns them to columns based on header positions.
Fastest-lap detection uses purple pixel analysis (HSV hue ~265-300 deg).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher

# ── Precompiled regexes ───────────────────────────────────────────────────────
_RE_POS_EXACT   = re.compile(r"\d{1,2}")
_RE_DIGIT       = re.compile(r"\d")
_RE_NORMALISE   = re.compile(r"[^a-z0-9 ]")
_RE_GAP_PATTERN = re.compile(r"\+\d+([:.]\d+)*")

import cv2
import easyocr
import numpy as np
from PIL import Image


@dataclass
class QualifyingResult:
    position: int
    driver: str
    team: str
    best_lap: str  # e.g. "37.00" (Q1 time in two-stage mode)
    gap: str       # e.g. "+0.20", "" for pole
    penalty: str = ""   # e.g. "+3pos", "" for none
    q2_lap: str = ""    # Q2 time, empty for Q1-eliminated drivers

    def to_dict(self) -> dict:
        return {
            "position": self.position,
            "driver": self.driver,
            "team": self.team,
            "best_lap": self.best_lap,
            "gap": self.gap,
            "penalty": self.penalty,
            "q2_lap": self.q2_lap,
        }

    @staticmethod
    def from_dict(d: dict) -> "QualifyingResult":
        return QualifyingResult(
            position=int(d["position"]),
            driver=str(d["driver"]),
            team=str(d["team"]),
            best_lap=str(d.get("best_lap", "")),
            gap=str(d.get("gap", "")),
            penalty=str(d.get("penalty", "")),
            q2_lap=str(d.get("q2_lap", "")),
        )


@dataclass
class DriverResult:
    position: int
    driver: str
    team: str
    time: str      # "25:05.12" for winner, "+17.13" for others
    best_lap: str  # e.g. "37.18"
    fastest_lap: bool = False
    pole_position: bool = False
    penalty: str = ""  # e.g. "+5s", "+3pos", "" for none

    def to_dict(self) -> dict:
        return {
            "position": self.position,
            "driver": self.driver,
            "team": self.team,
            "time": self.time,
            "best_lap": self.best_lap,
            "fastest_lap": self.fastest_lap,
            "pole_position": self.pole_position,
            "penalty": self.penalty,
        }

    @staticmethod
    def from_dict(d: dict) -> "DriverResult":
        return DriverResult(
            position=int(d["position"]),
            driver=str(d["driver"]),
            team=str(d["team"]),
            time=str(d["time"]),
            best_lap=str(d.get("best_lap", "")),
            fastest_lap=bool(d.get("fastest_lap", False)),
            pole_position=bool(d.get("pole_position", False)),
            penalty=str(d.get("penalty", "")),
        )


# ── helpers ───────────────────────────────────────────────────────────────────

def _bbox_x_center(bbox) -> float:
    return (bbox[0][0] + bbox[2][0]) / 2


def _bbox_y_center(bbox) -> float:
    return (bbox[0][1] + bbox[2][1]) / 2


def _group_into_rows(items: list, tolerance: int = 25) -> list[list]:
    """Cluster OCR items into rows by vertical proximity.

    After initial grouping, splits any row whose items span more than
    `tolerance` pixels vertically (catches header+P1 merges, etc.).
    """
    if not items:
        return []
    sorted_items = sorted(items, key=lambda x: _bbox_y_center(x[0]))
    rows: list[list] = [[sorted_items[0]]]
    row_y = _bbox_y_center(sorted_items[0][0])

    for item in sorted_items[1:]:
        y = _bbox_y_center(item[0])
        if abs(y - row_y) <= tolerance:
            rows[-1].append(item)
            row_y = sum(_bbox_y_center(i[0]) for i in rows[-1]) / len(rows[-1])
        else:
            rows.append([item])
            row_y = y

    # Split oversized rows: if items within a row span > tolerance in Y,
    # re-cluster them with tighter tolerance (half). This catches cases
    # where two actual rows got merged because the running average drifted.
    final_rows: list[list] = []
    for row in rows:
        ys = [_bbox_y_center(item[0]) for item in row]
        if max(ys) - min(ys) > tolerance:
            # Re-cluster this row with half tolerance
            final_rows.extend(_group_into_rows(row, tolerance=tolerance // 2))
        else:
            final_rows.append(row)

    # Sort rows by average Y, then sort items within each row by X
    final_rows.sort(key=lambda row: sum(_bbox_y_center(i[0]) for i in row) / len(row))
    for row in final_rows:
        row.sort(key=lambda x: _bbox_x_center(x[0]))

    return final_rows


def _purple_ratio(img_hsv: np.ndarray, bbox) -> float:
    """Fraction of pixels in bbox that are purple/violet (HSV hue ~260-310 deg)."""
    x1 = max(0, int(min(p[0] for p in bbox)))
    x2 = min(img_hsv.shape[1], int(max(p[0] for p in bbox)))
    y1 = max(0, int(min(p[1] for p in bbox)))
    y2 = min(img_hsv.shape[0], int(max(p[1] for p in bbox)))
    if x2 <= x1 or y2 <= y1:
        return 0.0
    region = img_hsv[y1:y2, x1:x2]
    h, s, v = region[:, :, 0], region[:, :, 1], region[:, :, 2]
    # OpenCV HSV hue is 0-179; purple ~130-155
    purple = (h >= 128) & (h <= 158) & (s > 80) & (v > 80)
    total = region.shape[0] * region.shape[1]
    return float(purple.sum()) / total if total > 0 else 0.0


def _build_col_ranges(col_x: dict[str, float], img_width: int) -> dict[str, tuple[float, float]]:
    """Build (left, right) pixel ranges for each column using midpoints."""
    ordered = sorted(col_x.items(), key=lambda kv: kv[1])
    ranges: dict[str, tuple[float, float]] = {}
    for i, (name, cx) in enumerate(ordered):
        left = (ordered[i - 1][1] + cx) / 2 if i > 0 else 0.0
        right = (cx + ordered[i + 1][1]) / 2 if i < len(ordered) - 1 else float(img_width)
        ranges[name] = (left, right)
    return ranges


def _clean_position(text: str) -> int | None:
    """Extract a 1-20 integer from an OCR'd position string.

    Position numbers in UR2D2 are always standalone 1-2 digit text.
    Reject anything longer than 3 chars to avoid extracting digits from
    driver names like 'sudjuche (20)' or 'Nikhil (103)'.
    """
    t = text.strip()
    if len(t) > 3:
        return None  # too long to be a position number
    t = (t.replace("O", "0").replace("o", "0")
         .replace("l", "1").replace("I", "1").replace("|", "1").replace("i", "1"))
    # Try exact 1-2 digit match first
    m = _RE_POS_EXACT.fullmatch(t)
    if m:
        n = int(m.group())
        if 1 <= n <= 20:
            return n
    # Fallback: extract first 1-2 digit sequence (handles "1." "1 " etc.)
    m = _RE_POS_EXACT.search(t)
    if m:
        n = int(m.group())
        if 1 <= n <= 20:
            return n
    return None


def _clean_best_lap(text: str) -> str:
    """Keep only if it looks like a lap time (contains digits and a dot), not points/text."""
    t = text.strip()
    if "." in t and _RE_DIGIT.search(t):
        return t
    return ""


def _normalise(text: str) -> str:
    """Lowercase, strip punctuation, collapse spaces."""
    return _RE_NORMALISE.sub("", text.lower()).strip()


# Fixed column orders for UR2D2 screenshots (left to right)
_RACE_COLUMNS = ["pos", "car", "driver", "team", "time", "best", "points", "player"]
_QUALI_COLUMNS = ["pos", "car", "driver", "team", "best", "gap", "player"]

# Hardcoded column center positions as fraction of image width.
# Measured from UR2D2 screenshots — the game always renders columns at
# the same relative positions regardless of resolution.
_RACE_COL_FRACTIONS = {
    "pos": 0.035, "car": 0.11, "driver": 0.24, "team": 0.45,
    "time": 0.59, "best": 0.68, "points": 0.76, "player": 0.88,
}
_QUALI_COL_FRACTIONS = {
    "pos": 0.035, "car": 0.11, "driver": 0.24, "team": 0.45,
    "best": 0.59, "gap": 0.68, "player": 0.88,
}


def _matches_header(t: str, col: str) -> bool:
    """Flexible header matching that tolerates common OCR variants."""
    n = _normalise(t)
    if col == "pos":
        return n.startswith("pos") or n == "p"
    if col == "car":
        return n == "car"
    if col == "driver":
        return "driver" in n or n in ("drver", "driv")
    if col == "team":
        return n == "team" or n == "tean"
    if col == "time":
        return n == "time" or n == "tme"
    if col == "best":
        return n == "best" or n == "bst"
    if col == "gap":
        return n in ("gap", "gp")
    if col == "points":
        return n in ("points", "pts", "point")
    if col == "player":
        return "player" in n
    return False


def _assign_columns(
    header_items: list, column_names: list[str]
) -> dict[str, float]:
    """Assign column names to header items via text matching + ordinal fallback.

    Pass 1: match header text to known column names (robust to missing items).
    Pass 2: any unmatched column names are assigned to remaining header items
            by left-to-right order (handles misread header text).
    """
    sorted_items = sorted(header_items, key=lambda item: _bbox_x_center(item[0]))
    col_x: dict[str, float] = {}
    used_indices: set[int] = set()

    # Pass 1: text matching
    for i, item in enumerate(sorted_items):
        for col in column_names:
            if col not in col_x and _matches_header(item[1], col):
                col_x[col] = _bbox_x_center(item[0])
                used_indices.add(i)
                break

    # Pass 2: ordinal fallback for unmatched columns
    remaining_names = [n for n in column_names if n not in col_x]
    remaining_indices = [i for i in range(len(sorted_items)) if i not in used_indices]
    for name, idx in zip(remaining_names, remaining_indices):
        col_x[name] = _bbox_x_center(sorted_items[idx][0])

    return col_x


# ── main parse functions ───────────────────────────────────────────────────────

_reader: easyocr.Reader | None = None


def _get_reader() -> easyocr.Reader:
    global _reader
    if _reader is None:
        print("Initialising EasyOCR (first run may take a moment)...")
        _reader = easyocr.Reader(["en"], gpu=False)
    return _reader


def _col_ranges_from_fractions(fractions: dict[str, float], img_width: int) -> dict[str, tuple[float, float]]:
    """Build column ranges from hardcoded fractional positions."""
    col_x = {name: frac * img_width for name, frac in fractions.items()}
    return _build_col_ranges(col_x, img_width)


def _find_data_start(rows: list[list]) -> int:
    """Find the first data row index.

    Falls back to header-text detection if no position number is found early.
    """
    KEYWORDS = {"pos", "driver", "team", "time", "best", "points", "gap"}

    # Strategy 1: find header row by text, data starts after it
    for i, row in enumerate(rows):
        words = set(_normalise(" ".join(item[1] for item in row)).split())
        if any(w.startswith("pos") for w in words) and "driver" in words:
            return i + 1

    for i, row in enumerate(rows):
        words = set(_normalise(" ".join(item[1] for item in row)).split())
        if "driver" in words and "team" in words:
            return i + 1

    # Strategy 2: row with most keyword hits
    best_score, best_idx = 0, None
    for i, row in enumerate(rows):
        words = set(_normalise(" ".join(item[1] for item in row)).split())
        score = sum(1 for kw in KEYWORDS if any(w.startswith(kw) for w in words))
        if score > best_score:
            best_score, best_idx = score, i

    if best_idx is not None and best_score >= 2:
        return best_idx + 1

    # No header found — parse everything (row 0 may be data with missing position)
    return 0


def parse_single_screenshot(image_path: str, verbose: bool = False) -> list[DriverResult]:
    """Parse one screenshot and return DriverResult list (unsorted)."""
    img_pil = Image.open(image_path).convert("RGB")
    img_bgr = cv2.cvtColor(np.array(img_pil), cv2.COLOR_RGB2BGR)
    img_hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)

    reader = _get_reader()
    raw = reader.readtext(img_bgr)
    rows = _group_into_rows(raw)

    if verbose:
        print(f"\n--- OCR rows in {image_path} ---")
        for i, row in enumerate(rows):
            texts = [item[1] for item in row]
            print(f"  Row {i:2d}: {texts}")
        print("---")

    data_start = _find_data_start(rows)

    if verbose:
        print(f"Data starts at row index: {data_start}")

    # ── Use hardcoded column positions ────────────────────────────────────────
    col_ranges = _col_ranges_from_fractions(_RACE_COL_FRACTIONS, img_pil.width)

    if verbose:
        print(f"Column ranges: { {k: (round(l), round(r)) for k, (l, r) in col_ranges.items()} }")

    # ── Parse data rows ───────────────────────────────────────────────────────
    # First pass: parse all rows, position may be None if OCR missed it
    parsed_rows: list[tuple[int | None, str, str, str, str, bool]] = []

    for row in rows[data_start:]:
        if not row:
            continue

        # Try to get position from leftmost item
        pos_num = _clean_position(row[0][1])
        # If position found, remaining items start at index 1; otherwise use all items
        data_items = row[1:] if pos_num is not None else row

        # Assign items to columns by header ranges (skip "pos" and "car")
        row_data: dict[str, list[str]] = {c: [] for c in col_ranges if c not in ("pos", "car")}
        best_bboxes: list = []

        for item in data_items:
            bbox, text, _ = item
            cx = _bbox_x_center(bbox)
            for col_name, (left, right) in col_ranges.items():
                if col_name in ("pos", "car"):
                    continue
                if left <= cx < right:
                    row_data[col_name].append(text.strip())
                    if col_name == "best":
                        best_bboxes.append(bbox)
                    break

        driver = " ".join(row_data.get("driver", [])).strip()
        team = " ".join(row_data.get("team", [])).strip()
        time_str = " ".join(row_data.get("time", [])).strip()
        best_str = _clean_best_lap(" ".join(row_data.get("best", [])).strip())

        if not driver:
            continue

        is_fl = any(_purple_ratio(img_hsv, bb) > 0.05 for bb in best_bboxes)
        parsed_rows.append((pos_num, driver, team, time_str, best_str, is_fl))

    if verbose:
        print(f"\nParsed {len(parsed_rows)} data rows before position fill:")
        for i, (p, d, t, tm, bl, fl) in enumerate(parsed_rows):
            print(f"  [{i:2d}] pos={p!s:>4s}  driver={d!r:30s}  team={t!r:25s}  time={tm!r:12s}  best={bl!r}")

    # Second pass: fill in missing positions using detected ones as anchors
    # (positions are always sequential in the results table)
    _fill_positions(parsed_rows, verbose=verbose)

    results: list[DriverResult] = []
    for pos, driver, team, time_str, best_str, is_fl in parsed_rows:
        if pos is None:
            continue  # couldn't determine position even after inference
        # OCR often reads ":" as "." — fix times like "25.11.12" → "25:11.12"
        if time_str and time_str.count(".") == 2 and ":" not in time_str:
            time_str = time_str.replace(".", ":", 1)
        # OCR often reads "+" as "4" — fix for non-P1 gaps
        if pos != 1 and time_str and time_str[0] == "4" and not time_str.startswith("4:"):
            time_str = "+" + time_str[1:]
        results.append(DriverResult(
            position=pos,
            driver=driver,
            team=team,
            time=time_str,
            best_lap=best_str,
            fastest_lap=is_fl,
        ))

    return results


def _fill_positions(parsed_rows: list, verbose: bool = False) -> None:
    """Fill in missing positions using ALL detected positions as anchors.

    Validates anchors for monotonicity first (positions must increase down
    the table). Discards anchors that break this rule — they're OCR errors
    like "12" misread as "1". Then uses nearest valid anchor to infer
    missing positions.
    """
    # Collect all raw anchors (rows with detected positions)
    raw_anchors = [(i, row[0]) for i, row in enumerate(parsed_rows) if row[0] is not None]

    if not raw_anchors:
        if verbose:
            print("  WARNING: No positions detected at all — cannot infer any")
        return

    if verbose:
        print(f"  Raw position anchors: {raw_anchors}")

    # Validate monotonicity: positions must increase with row index.
    # Keep only anchors that form a valid increasing sequence.
    anchors: list[tuple[int, int]] = []
    for row_idx, pos in raw_anchors:
        if not anchors or pos > anchors[-1][1]:
            anchors.append((row_idx, pos))
        else:
            # This anchor breaks monotonicity — OCR misread (e.g. "12" → "1")
            if verbose:
                print(f"  Discarded anchor P{pos} at row {row_idx} (breaks monotonicity after P{anchors[-1][1]})")
            # Clear the bad position from parsed_rows so it gets inferred instead
            parsed_rows[row_idx] = (None,) + parsed_rows[row_idx][1:]

    if verbose:
        print(f"  Valid anchors: {anchors}")
        none_count = sum(1 for r in parsed_rows if r[0] is None)
        print(f"  Rows needing position inference: {none_count}/{len(parsed_rows)}")

    # For each None row, use the nearest anchor to infer position
    for i in range(len(parsed_rows)):
        if parsed_rows[i][0] is not None:
            continue
        # Find nearest anchor
        nearest = min(anchors, key=lambda a: abs(a[0] - i))
        inferred = nearest[1] + (i - nearest[0])
        if 1 <= inferred <= 20:
            parsed_rows[i] = (inferred,) + parsed_rows[i][1:]
            if verbose:
                print(f"    Row {i}: inferred P{inferred} from anchor P{nearest[1]} at row {nearest[0]}")


def _clean_gap(text: str) -> str:
    """Return text if it looks like a qualifying gap ('+0.20', '+1:23.45'), else ''."""
    t = text.strip()
    if _RE_GAP_PATTERN.fullmatch(t):
        return t
    return ""


_RE_TIME_MINSSEC = re.compile(r"(\d+):(\d+\.\d+)")
_RE_TIME_DECIMAL = re.compile(r"\d+(\.\d+)?")


def _parse_gap_seconds(time_str: str) -> float | None:
    """Convert '37.00' or '+1:23.456' or '+83.08' to seconds."""
    s = time_str.strip().lstrip("+")
    m = _RE_TIME_MINSSEC.fullmatch(s)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    m = _RE_TIME_DECIMAL.fullmatch(s)
    if m:
        return float(s)
    return None


def _format_gap(diff_seconds: float) -> str:
    """Format a gap in seconds as '+X.XXX' or '+M:SS.XXX'."""
    if diff_seconds < 60:
        return f"+{diff_seconds:.3f}"
    mins = int(diff_seconds) // 60
    secs = diff_seconds - mins * 60
    return f"+{mins}:{secs:06.3f}"


def parse_single_qualifying_screenshot(image_path: str, verbose: bool = False) -> list[QualifyingResult]:
    """Parse one qualifying screenshot and return QualifyingResult list (unsorted)."""
    img_pil = Image.open(image_path).convert("RGB")

    reader = _get_reader()
    raw = reader.readtext(image_path)
    rows = _group_into_rows(raw)

    if verbose:
        print(f"\n--- OCR rows in {image_path} ---")
        for i, row in enumerate(rows):
            texts = [item[1] for item in row]
            print(f"  Row {i:2d}: {texts}")
        print("---")

    data_start = _find_data_start(rows)

    if verbose:
        print(f"Data starts at row index: {data_start}")

    # ── Use hardcoded column positions ────────────────────────────────────────
    col_ranges = _col_ranges_from_fractions(_QUALI_COL_FRACTIONS, img_pil.width)

    if verbose:
        print(f"Column ranges: { {k: (round(l), round(r)) for k, (l, r) in col_ranges.items()} }")

    # First pass: parse all rows, position may be None if OCR missed it
    parsed_rows: list[tuple[int | None, str, str, str, str]] = []

    for row in rows[data_start:]:
        if not row:
            continue

        # Try to get position from leftmost item
        pos_num = _clean_position(row[0][1])
        data_items = row[1:] if pos_num is not None else row

        # Assign items to columns by header ranges (skip "pos" and "car")
        row_data: dict = {c: [] for c in col_ranges if c not in ("pos", "car")}

        for item in data_items:
            bbox, text, _ = item
            cx = _bbox_x_center(bbox)
            for col_name, (left, right) in col_ranges.items():
                if col_name in ("pos", "car"):
                    continue
                if left <= cx < right:
                    row_data[col_name].append(text.strip())
                    break

        driver = " ".join(row_data.get("driver", [])).strip()
        team = " ".join(row_data.get("team", [])).strip()
        best_str = " ".join(row_data.get("best", [])).strip()
        raw_gap = " ".join(row_data.get("gap", [])).strip()
        # OCR often reads "+" as "4" — fix before gap validation
        if raw_gap and raw_gap[0] == "4" and not raw_gap.startswith("4:"):
            raw_gap = "+" + raw_gap[1:]
        gap_str = _clean_gap(raw_gap)

        if not driver:
            continue

        parsed_rows.append((pos_num, driver, team, best_str, gap_str))

    if verbose:
        print(f"\nParsed {len(parsed_rows)} data rows before position fill:")
        for i, (p, d, t, bl, g) in enumerate(parsed_rows):
            print(f"  [{i:2d}] pos={p!s:>4s}  driver={d!r:30s}  team={t!r:25s}  best={bl!r:10s}  gap={g!r}")

    # Second pass: fill in missing positions
    _fill_positions(parsed_rows, verbose=verbose)

    results: list[QualifyingResult] = []
    for pos, driver, team, best_str, gap_str in parsed_rows:
        if pos is None:
            continue
        # OCR often reads "+" as "4" — fix for non-P1 gaps
        if pos != 1 and gap_str and gap_str[0] == "4" and not gap_str.startswith("4:"):
            gap_str = "+" + gap_str[1:]
        results.append(QualifyingResult(
            position=pos,
            driver=driver,
            team=team,
            best_lap=best_str,
            gap=gap_str,
        ))

    return results


def _merge_batches(batches: list[list[QualifyingResult]]) -> list[QualifyingResult]:
    """Merge multiple qualifying batches by position (P1-containing batch is primary)."""
    if not batches:
        return []
    primary_idx = next(
        (i for i, batch in enumerate(batches) if any(r.position == 1 for r in batch)),
        0,
    )
    seen: dict[int, QualifyingResult] = {}
    for result in batches[primary_idx]:
        seen[result.position] = result
    for i, batch in enumerate(batches):
        if i == primary_idx:
            continue
        for result in batch:
            if result.position not in seen:
                seen[result.position] = result
    return sorted(seen.values(), key=lambda r: r.position)


def _merge_batches_by_name(batches: list[list[QualifyingResult]]) -> list[QualifyingResult]:
    """Merge multiple batches by normalized driver name (first seen wins).

    Used in two-stage mode where positions are re-computed later anyway,
    avoiding the position-based dedup that can drop drivers with bad OCR positions.
    """
    seen: dict[str, QualifyingResult] = {}
    # Primary batch first (the one with position 1)
    primary_idx = next(
        (i for i, batch in enumerate(batches) if any(r.position == 1 for r in batch)),
        0,
    )
    for result in batches[primary_idx]:
        norm = _normalise(result.driver)
        if norm not in seen:
            seen[norm] = result
    for i, batch in enumerate(batches):
        if i == primary_idx:
            continue
        for result in batch:
            norm = _normalise(result.driver)
            if norm not in seen:
                seen[norm] = result
    return list(seen.values())


def _fuzzy_find(needle: str, haystack: dict[str, QualifyingResult],
                used: set[str]) -> str | None:
    """Find best fuzzy match for *needle* in *haystack* keys, skipping *used*."""
    best_match, best_ratio = None, 0.0
    for key in haystack:
        if key in used:
            continue
        ratio = SequenceMatcher(None, needle, key).ratio()
        if ratio > best_ratio:
            best_ratio = ratio
            best_match = key
    return best_match if best_match and best_ratio > 0.8 else None


def _merge_two_stage(q1_results: list[QualifyingResult],
                     q2_results: list[QualifyingResult]) -> list[QualifyingResult]:
    """Merge Q1 and Q2 results — Q2 is the primary source for top drivers.

    Q2 drivers (sorted by Q2 time) come first, then Q1-eliminated (sorted by Q1 time).
    Gap is relative to Q2 pole for Q2 drivers; empty for Q1-eliminated.
    """
    # Build Q1 lookup by normalized name
    q1_by_name: dict[str, QualifyingResult] = {}
    for r in q1_results:
        q1_by_name[_normalise(r.driver)] = r

    used_q1_names: set[str] = set()

    # Q2 is primary — for each Q2 driver, find their Q1 time
    q2_final: list[QualifyingResult] = []
    for q2r in q2_results:
        q2_norm = _normalise(q2r.driver)
        q2_best = q2r.best_lap  # save Q2 time before overwrite

        # Try exact match, then fuzzy fallback
        match_key = q2_norm if q2_norm in q1_by_name else None
        if match_key is None:
            match_key = _fuzzy_find(q2_norm, q1_by_name, used_q1_names)

        if match_key:
            q1r = q1_by_name[match_key]
            # Use Q1 team name (more reliable OCR) and Q1 time as best_lap
            q2r.team = q1r.team
            q2r.best_lap = q1r.best_lap   # Q1 time
            q2r.q2_lap = q2_best           # Q2 time
            used_q1_names.add(match_key)
            print(f"    Q2 match: '{q2r.driver}' -> Q1 '{q1r.driver}' "
                  f"(Q1: {q1r.best_lap}, Q2: {q2_best})")
        else:
            # No Q1 match — use Q2 data only
            q2r.q2_lap = q2_best
            print(f"    Q2 no match: '{q2r.driver}' (Q2: {q2_best})")

        q2_final.append(q2r)

    # Q1-eliminated = everyone in Q1 not matched to a Q2 driver
    q1_only = [r for name, r in q1_by_name.items() if name not in used_q1_names]

    # Sort Q2 by Q2 time, Q1-eliminated by Q1 time
    def _time_key(t: str) -> float:
        v = _parse_gap_seconds(t)
        return v if v is not None else float("inf")

    q2_final.sort(key=lambda r: _time_key(r.q2_lap))
    q1_only.sort(key=lambda r: _time_key(r.best_lap))

    combined = q2_final + q1_only

    # Compute Q2 pole time and gaps
    q2_pole: float | None = None
    for r in q2_final:
        t = _parse_gap_seconds(r.q2_lap)
        if t is not None and (q2_pole is None or t < q2_pole):
            q2_pole = t

    for i, r in enumerate(combined):
        r.position = i + 1
        if r.q2_lap and q2_pole is not None:
            t = _parse_gap_seconds(r.q2_lap)
            if t is not None and i > 0:
                diff = t - q2_pole
                r.gap = _format_gap(diff) if diff > 0 else ""
            else:
                r.gap = ""
        else:
            r.gap = ""  # Q1-eliminated: no gap

    return combined


def parse_qualifying_screenshots(image_paths: list[str],
                                 two_stage: bool = False) -> list[QualifyingResult]:
    """Parse one or more qualifying screenshots and merge.

    When two_stage=True, auto-classifies screenshots as Q1 (>=10 rows)
    or Q2 (<10 rows) and merges them with separate Q1/Q2 columns.
    When two_stage=False, uses the original single-column merge logic.
    """
    all_batches: list[list[QualifyingResult]] = []
    for path in image_paths:
        print(f"  Parsing {path} ...")
        try:
            results = parse_single_qualifying_screenshot(path, verbose=True)
            print(f"  -> Found {len(results)} drivers")
            all_batches.append(results)
        except Exception as e:
            print(f"  -> ERROR: {e}")
            raise

    if not all_batches:
        return []

    if not two_stage:
        return _merge_batches(all_batches)

    # Two-stage: classify batches by row count
    q1_batches: list[list[QualifyingResult]] = []
    q2_batches: list[list[QualifyingResult]] = []
    for batch in all_batches:
        if len(batch) < 10:
            print(f"  -> Classified as Q2 ({len(batch)} drivers)")
            q2_batches.append(batch)
        else:
            print(f"  -> Classified as Q1 ({len(batch)} drivers)")
            q1_batches.append(batch)

    # Name-based merge for Q1 — avoids dropping drivers when OCR
    # infers duplicate positions (e.g. MatiMar82 and Kad'O both get P14)
    q1_merged = _merge_batches_by_name(q1_batches) if q1_batches else []
    # Flatten Q2 batches — no position-based dedup (avoids dropping
    # drivers when OCR infers duplicate positions within a single batch)
    q2_merged = [r for batch in q2_batches for r in batch]

    if not q2_merged:
        # No Q2 data found — fall back to single-column
        print("  -> No Q2 screenshots detected, falling back to single-column")
        return _merge_batches(all_batches)

    return _merge_two_stage(q1_merged, q2_merged)


def parse_screenshots(image_paths: list[str]) -> list[DriverResult]:
    """Parse one or more screenshots and merge by position (first seen wins)."""
    seen: dict[int, DriverResult] = {}
    for path in image_paths:
        print(f"  Parsing {path} ...")
        try:
            results = parse_single_screenshot(path, verbose=True)
            print(f"  -> Found {len(results)} drivers")
            for result in results:
                if result.position not in seen:
                    seen[result.position] = result
        except Exception as e:
            print(f"  -> ERROR: {e}")
            raise
    return sorted(seen.values(), key=lambda r: r.position)

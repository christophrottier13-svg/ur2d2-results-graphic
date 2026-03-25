"""
Penalty application logic for race and qualifying results.

Supported penalty formats (case-insensitive, leading + optional):
  Time:     "5s", "+5s", "10.5s"
  Position: "3pos", "+3pos", "3p", "+3p"
  DSQ:      "DSQ" — disqualified (sent behind all DNFs; time/gap set to "DSQ")

Race penalty algorithm:
  1. Convert all times to absolute seconds (winner time + gaps).
  2. Apply time penalties to absolute times.
  3. Re-sort by absolute time (DNFs always last).
  4. Reconstruct displayed times/gaps from new P1 baseline.
  5. Apply position penalties (front-to-back; capped at last non-DNF).
  6. Renumber positions 1..N.
  7. Move DSQ drivers to the very end (after DNFs); set their time to "DSQ".
  8. Final renumber 1..N.
  9. Preserve penalty label on each driver for badge display.

Qualifying penalty algorithm:
  Position penalties only — same steps 5, 6.
  DSQ — moved to end with gap set to "DSQ"; renumber 1..N.
"""

from __future__ import annotations

import re
from copy import deepcopy

from parser import DriverResult, QualifyingResult

# ── Penalty parsing ───────────────────────────────────────────────────────────

_RE_TIME_PEN = re.compile(r"^\+?(\d+\.?\d*)s$", re.IGNORECASE)
_RE_POS_PEN  = re.compile(r"^\+?(\d+)(pos|p)$", re.IGNORECASE)


def _parse_penalty(s: str) -> tuple[float, int]:
    """Return (time_seconds, position_places). Unknown format → (0, 0)."""
    s = s.strip()
    m = _RE_TIME_PEN.match(s)
    if m:
        return (float(m.group(1)), 0)
    m = _RE_POS_PEN.match(s)
    if m:
        return (0.0, int(m.group(1)))
    return (0.0, 0)


def _is_dsq(s: str) -> bool:
    """Return True if the penalty string represents a disqualification."""
    return s.strip().upper() == "DSQ"


# ── Time helpers ──────────────────────────────────────────────────────────────

_RE_WINNER_TIME = re.compile(r"^(?:(\d+):)?(\d+):(\d+\.\d+)$")
_RE_GAP_MINSSEC = re.compile(r"(\d+):(\d+\.\d+)")
_RE_GAP_DECIMAL = re.compile(r"\d+(?:\.\d+)?")


def _parse_winner_time(s: str) -> float | None:
    """Parse MM:SS.hh or H:MM:SS.hh → total seconds. Returns None if unrecognised."""
    m = _RE_WINNER_TIME.match(s.strip())
    if not m:
        return None
    hours   = int(m.group(1)) if m.group(1) else 0
    minutes = int(m.group(2))
    secs    = float(m.group(3))
    return hours * 3600 + minutes * 60 + secs


def _format_winner_time(total_secs: float) -> str:
    """Format seconds back to MM:SS.hh (2 decimal places, same as game output)."""
    total_secs = max(0.0, total_secs)
    mins = int(total_secs) // 60
    secs = total_secs - mins * 60
    return f"{mins}:{secs:05.2f}"


def _parse_gap_seconds(s: str) -> float | None:
    """Parse '+17.13' or '+1:23.456' → seconds. Returns None if unrecognised."""
    stripped = s.strip().lstrip("+")
    m = _RE_GAP_MINSSEC.fullmatch(stripped)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    m = _RE_GAP_DECIMAL.fullmatch(stripped)
    if m:
        return float(stripped)
    return None


def _format_gap(diff: float) -> str:
    """Format a gap in seconds as '+X.XXX' or '+M:SS.XXX'."""
    if diff < 60:
        return f"+{diff:.3f}"
    mins = int(diff) // 60
    secs = diff - mins * 60
    return f"+{mins}:{secs:06.3f}"


# ── Race penalties ────────────────────────────────────────────────────────────

def apply_race_penalties(results: list[DriverResult]) -> list[DriverResult]:
    """Return a new list with penalties applied, positions renumbered 1..N."""
    if not results:
        return results

    drivers = deepcopy(results)

    # ── Step 1: parse winner's absolute time ──────────────────────────────────
    winner = drivers[0]
    winner_secs = _parse_winner_time(winner.time)

    # If we can't parse the winner's time, skip time-penalty recalculation
    # and fall through to position-only logic.
    can_recalc = winner_secs is not None

    # ── Step 2: build absolute times ─────────────────────────────────────────
    abs_times: list[float] = []
    for d in drivers:
        if not can_recalc:
            abs_times.append(float("inf"))
            continue
        if d is winner:
            abs_times.append(winner_secs)
        else:
            gap = _parse_gap_seconds(d.time)
            if gap is None:
                abs_times.append(float("inf"))   # treat as DNF
            else:
                abs_times.append(winner_secs + gap)

    # ── Step 3: apply time penalties ─────────────────────────────────────────
    has_time_penalty = False
    for i, d in enumerate(drivers):
        if _is_dsq(d.penalty):
            continue  # DSQ drivers are moved to the end at step 8
        time_secs, _ = _parse_penalty(d.penalty)
        if time_secs > 0 and abs_times[i] < float("inf"):
            abs_times[i] += time_secs
            has_time_penalty = True

    # ── Step 4: re-sort by abs_time if any time penalty was applied ───────────
    if has_time_penalty and can_recalc:
        paired = sorted(zip(abs_times, drivers), key=lambda x: x[0])
        abs_times = [p[0] for p in paired]
        drivers   = [p[1] for p in paired]

    # ── Step 5: reconstruct displayed times/gaps from new P1 ─────────────────
    if can_recalc and (has_time_penalty or any(_parse_penalty(d.penalty)[0] > 0 for d in drivers)):
        new_p1_secs = next((t for t in abs_times if t < float("inf")), None)
        if new_p1_secs is not None:
            for i, d in enumerate(drivers):
                if abs_times[i] == float("inf"):
                    pass   # keep original DNF time string
                elif i == 0 or abs_times[i] == new_p1_secs:
                    d.time = _format_winner_time(abs_times[i])
                else:
                    d.time = _format_gap(abs_times[i] - new_p1_secs)

    # ── Step 6: apply position penalties (front-to-back) ─────────────────────
    last_non_dnf = max(
        (i for i, t in enumerate(abs_times) if t < float("inf")),
        default=len(drivers) - 1,
    )

    penalized: set[int] = set()
    i = 0
    while i < len(drivers):
        d = drivers[i]
        if _is_dsq(d.penalty):
            i += 1
            continue
        _, pos_places = _parse_penalty(d.penalty)
        if pos_places > 0 and id(d) not in penalized and abs_times[i] < float("inf"):
            target = min(i + pos_places, last_non_dnf)
            if target != i:
                penalized.add(id(d))
                # Move driver from i to target; also move their abs_time
                drivers.insert(target, drivers.pop(i))
                abs_times.insert(target, abs_times.pop(i))
                # Don't increment i — the next driver has shifted into slot i
                continue
        i += 1

    # ── Step 7: renumber positions 1..N ──────────────────────────────────────
    for idx, d in enumerate(drivers):
        d.position = idx + 1

    # ── Step 8: move DSQ drivers to the very end (after all DNFs) ────────────
    non_dsq  = [d for d in drivers if not _is_dsq(d.penalty)]
    dsq_list = [d for d in drivers if _is_dsq(d.penalty)]
    for d in dsq_list:
        d.time = "DSQ"
    drivers = non_dsq + dsq_list

    # ── Step 9: final renumber ────────────────────────────────────────────────
    for idx, d in enumerate(drivers):
        d.position = idx + 1

    return drivers


# ── Qualifying penalties ──────────────────────────────────────────────────────

def apply_quali_penalties(results: list[QualifyingResult]) -> list[QualifyingResult]:
    """Return a new list with position penalties applied, positions renumbered 1..N."""
    if not results:
        return results

    drivers = deepcopy(results)

    # Determine DNQ: best_lap empty or clearly non-numeric
    def _is_dnq(d: QualifyingResult) -> bool:
        bl = d.best_lap.strip()
        if not bl:
            return True
        try:
            float(bl.replace(":", ""))
            return False
        except ValueError:
            return True

    last_non_dnq = max(
        (i for i, d in enumerate(drivers) if not _is_dnq(d) and not _is_dsq(d.penalty)),
        default=len(drivers) - 1,
    )

    # Apply position penalties front-to-back (skip DSQ drivers)
    penalized: set[int] = set()
    i = 0
    while i < len(drivers):
        d = drivers[i]
        if _is_dsq(d.penalty):
            i += 1
            continue
        _, pos_places = _parse_penalty(d.penalty)
        if pos_places > 0 and id(d) not in penalized and not _is_dnq(d):
            target = min(i + pos_places, last_non_dnq)
            if target != i:
                penalized.add(id(d))
                drivers.insert(target, drivers.pop(i))
                continue
        i += 1

    # Move DSQ drivers to the very end (after all DNQs)
    non_dsq  = [d for d in drivers if not _is_dsq(d.penalty)]
    dsq_list = [d for d in drivers if _is_dsq(d.penalty)]
    for d in dsq_list:
        d.gap = "DSQ"
    drivers = non_dsq + dsq_list

    # Renumber 1..N
    for idx, d in enumerate(drivers):
        d.position = idx + 1

    return drivers


# ── Recalculate (reorder + recompute gaps) ───────────────────────────────────

def recalculate_race(results: list[DriverResult], ref_time: str = "") -> list[DriverResult]:
    """Sort by position, recompute gaps from the P1 winner time.

    ref_time: the original P1 winner time from before user edits.  Used as
              the reference for converting gap-format entries to absolute
              seconds.  Falls back to the first absolute time in the data.
    """
    if not results:
        return results

    drivers = deepcopy(results)
    drivers.sort(key=lambda d: d.position)

    # Use the original P1 time as the reference for gap→absolute conversion.
    # This is critical: gap values in the table are relative to the ORIGINAL
    # P1, not necessarily the current (possibly edited) P1 time.
    ref_secs: float | None = _parse_winner_time(ref_time) if ref_time else None
    if ref_secs is None:
        # Fallback: first absolute time found in the sorted list
        for d in drivers:
            parsed = _parse_winner_time(d.time)
            if parsed is not None:
                ref_secs = parsed
                break

    # Build absolute times for all drivers
    abs_times: list[float] = []
    for d in drivers:
        if ref_secs is None:
            abs_times.append(float("inf"))
            continue
        parsed = _parse_winner_time(d.time)
        if parsed is not None:
            abs_times.append(parsed)
        else:
            gap = _parse_gap_seconds(d.time)
            if gap is not None:
                abs_times.append(ref_secs + gap)
            else:
                abs_times.append(float("inf"))  # DNF / DSQ / empty

    # Renumber positions 1..N
    for idx, d in enumerate(drivers):
        d.position = idx + 1

    # Recompute gaps from the new P1
    if ref_secs is not None:
        new_p1_abs = abs_times[0]
        if new_p1_abs < float("inf"):
            for i, d in enumerate(drivers):
                if abs_times[i] == float("inf"):
                    pass  # keep original time (DNF, DSQ, etc.)
                elif i == 0:
                    d.time = _format_winner_time(abs_times[i])
                else:
                    d.time = _format_gap(abs_times[i] - new_p1_abs)

    return drivers


def recalculate_qualifying(results: list[QualifyingResult]) -> list[QualifyingResult]:
    """Sort by position, recompute gaps from fastest Q2 time (Q2 drivers only)."""
    if not results:
        return results

    drivers = deepcopy(results)
    drivers.sort(key=lambda d: d.position)

    # Renumber positions 1..N
    for idx, d in enumerate(drivers):
        d.position = idx + 1

    # Find fastest Q2 time as the reference
    q2_pole_secs: float | None = None
    for d in drivers:
        q2 = d.q2_lap.strip() if d.q2_lap else ""
        if not q2:
            continue
        try:
            secs = float(q2)
            if q2_pole_secs is None or secs < q2_pole_secs:
                q2_pole_secs = secs
        except ValueError:
            pass

    # Recompute gaps — only for Q2 drivers, relative to fastest Q2 time
    if q2_pole_secs is not None:
        for d in drivers:
            q2 = d.q2_lap.strip() if d.q2_lap else ""
            if not q2:
                d.gap = ""  # Q1-eliminated — no gap
                continue
            try:
                q2_secs = float(q2)
            except ValueError:
                d.gap = ""
                continue
            diff = q2_secs - q2_pole_secs
            d.gap = "" if diff == 0.0 else _format_gap(diff)

    return drivers

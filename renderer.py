"""
Renders F1-style race and qualifying classification graphics from result data.
"""

from __future__ import annotations

import json
import re
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from team_colors import get_team_color

# ── Canvas & layout constants ─────────────────────────────────────────────────

CANVAS_WIDTH = 1000
ROW_HEIGHT   = 56
HEADER_HEIGHT = 100
FOOTER_PAD   = 30
FL_FOOTER_H  = 40    # fastest-lap footer bar height
Q1_BREAK_H   = 32
FLAG_MAX_H   = 18

# Shared column x-positions
X_LEFT_PAD     = 40
X_POS_BOX_LEFT = X_LEFT_PAD
POS_BOX_SIZE   = 32
X_STRIPE_LEFT  = X_POS_BOX_LEFT + POS_BOX_SIZE + 6   # 78
STRIPE_W       = 5
STRIPE_H       = 36
STRIPE_GLOW_R  = 6    # pixels of glow halo around stripe
X_DRIVER       = X_STRIPE_LEFT + STRIPE_W + 14        # 97
X_TEAM         = 430
CAR_IMG_H      = 30   # car image height (~25% bigger than 24)
CAR_IMG_GAP    = 8    # gap between car image and team text
CAR_COL_W      = 56   # reserved width for car column (image + gap)
X_RIGHT_PAD    = CANVAS_WIDTH - 40                    # 960

# Race-specific
X_TIME_RIGHT    = 873
X_PENALTY_LEFT  = 743   # penalty badge, ≥30px left of GAP column
X_FL_LEFT       = 889
X_PP_LEFT       = 931

# Qualifying-specific (single-column mode)
X_QUALI_BEST_RIGHT   = 808
X_QUALI_PENALTY_LEFT = 841   # penalty badge, between best lap and gap
X_QUALI_GAP_RIGHT    = 963

# Qualifying two-stage mode (Q1 + Q2 columns) — wider canvas
CANVAS_WIDTH_2COL        = 1100
X_QUALI_Q1_RIGHT         = 820
X_QUALI_Q2_RIGHT         = 930
X_QUALI_Q2_PENALTY_LEFT  = 945
X_QUALI_Q2_GAP_RIGHT     = 1063

TITLE_Y_NO_EVENT   = 48
TITLE_Y_WITH_EVENT = 30
EVENT_SUBTITLE_Y   = 68

# ── Colours ───────────────────────────────────────────────────────────────────

BG               = (21, 21, 30)
ROW_SEP          = (42, 42, 62)
Q1_SEP_COLOR     = (62, 62, 88)
TEXT_WHITE       = (255, 255, 255)
TEXT_GREY        = (220, 220, 228)
TEXT_DIM         = (110, 110, 130)
POS_BOX_BG       = (255, 255, 255)
POS_BOX_TEXT     = (20, 20, 30)
POS_BOX_DNF_BG   = (80, 80, 90)
POS_BOX_DNF_TEXT = (190, 190, 200)
FL_PURPLE        = (155, 0, 255)
PP_GREEN         = (0, 185, 80)
PENALTY_RED      = (210, 38, 38)

# Header gradient: left-edge tint (slight cool-purple warmth)
_HEADER_LEFT = (32, 26, 46)


# ── Font helpers ──────────────────────────────────────────────────────────────

def _load_font(names: list[str], size: int) -> ImageFont.FreeTypeFont:
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except (IOError, OSError):
            continue
    return ImageFont.load_default()


_fonts_cache: dict | None = None


def _fonts() -> dict[str, ImageFont.FreeTypeFont]:
    global _fonts_cache
    if _fonts_cache is not None:
        return _fonts_cache
    bold_candidates = [
        "C:/Windows/Fonts/seguibl.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
    ]
    reg_candidates = [
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/calibri.ttf",
    ]
    _fonts_cache = {
        "title":   _load_font(bold_candidates, 42),
        "event":   _load_font(bold_candidates, 18),
        "pos":     _load_font(bold_candidates, 18),
        "driver":  _load_font(bold_candidates, 21),
        "team":    _load_font(reg_candidates,  20),
        "time":    _load_font(reg_candidates,  18),
        "fl":      _load_font(bold_candidates, 13),
        "col_hdr": _load_font(reg_candidates,  12),
    }
    return _fonts_cache


# ── Gradient / blend helpers ──────────────────────────────────────────────────

def _blend(c1: tuple[int, int, int], c2: tuple[int, int, int],
           t: float) -> tuple[int, int, int]:
    """Linear interpolate between two RGB tuples. t=0 → c1, t=1 → c2."""
    return (
        int(c1[0] + (c2[0] - c1[0]) * t),
        int(c1[1] + (c2[1] - c1[1]) * t),
        int(c1[2] + (c2[2] - c1[2]) * t),
    )


def _draw_header_gradient(draw: ImageDraw.ImageDraw,
                          canvas_w: int = CANVAS_WIDTH) -> None:
    """Subtle left-to-right gradient across the header background."""
    for x in range(canvas_w):
        t = (1.0 - x / canvas_w) * 0.7     # full left-tint → BG at right
        draw.line([(x, 0), (x, HEADER_HEIGHT - 1)], fill=_blend(BG, _HEADER_LEFT, t))


def _draw_row_wash(draw: ImageDraw.ImageDraw, row_y: int,
                   team_rgb: tuple[int, int, int],
                   canvas_w: int = CANVAS_WIDTH) -> None:
    """Team-colour gradient wash extending across most of the row, very faint."""
    wash_w = int(canvas_w * 0.65)   # 65% of canvas width
    for x in range(wash_w):
        # Gentle ease-out: most opacity on the left, trails off smoothly
        t = (1.0 - x / wash_w) ** 2.2 * 0.18
        draw.line([(x, row_y), (x, row_y + ROW_HEIGHT - 1)],
                  fill=_blend(BG, team_rgb, t))


# ── Text drawing helpers ───────────────────────────────────────────────────────

def _text_w(draw: ImageDraw.ImageDraw, text: str, font) -> int:
    bb = draw.textbbox((0, 0), text, font=font)
    return bb[2] - bb[0]


def _draw_vc(draw: ImageDraw.ImageDraw, x: int, y_center: int,
             text: str, font, fill) -> None:
    """Draw text left-aligned at x, vertically centered at y_center."""
    bb = draw.textbbox((0, 0), text, font=font)
    draw_y = y_center - (bb[1] + bb[3]) // 2
    draw.text((x, draw_y), text, fill=fill, font=font)


def _draw_vc_shadow(draw: ImageDraw.ImageDraw, x: int, y_center: int,
                    text: str, font, fill) -> None:
    """Draw text with a subtle 1px drop shadow, vertically centered."""
    bb = draw.textbbox((0, 0), text, font=font)
    draw_y = y_center - (bb[1] + bb[3]) // 2
    draw.text((x + 1, draw_y + 1), text, fill=(4, 4, 10), font=font)   # shadow
    draw.text((x, draw_y),         text, fill=fill,       font=font)   # main


def _draw_hvc(draw: ImageDraw.ImageDraw, x_center: int, y_center: int,
              text: str, font, fill) -> None:
    """Draw text horizontally and vertically centered at (x_center, y_center)."""
    bb = draw.textbbox((0, 0), text, font=font)
    draw_x = x_center - (bb[0] + bb[2]) // 2
    draw_y = y_center - (bb[1] + bb[3]) // 2
    draw.text((draw_x, draw_y), text, fill=fill, font=font)


def _draw_rc(draw: ImageDraw.ImageDraw, x_right: int, y_center: int,
             text: str, font, fill) -> None:
    """Draw text right-aligned at x_right, vertically centered at y_center."""
    bb = draw.textbbox((0, 0), text, font=font)
    draw_x = x_right - (bb[2] - bb[0])
    draw_y = y_center - (bb[1] + bb[3]) // 2
    draw.text((draw_x, draw_y), text, fill=fill, font=font)


def _draw_small_badge(draw: ImageDraw.ImageDraw, x_left: int, row_mid: int,
                      text: str, color, font) -> None:
    """Draw a small coloured badge at x_left, vertically centered at row_mid."""
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    pad = 5
    badge_top    = row_mid - th // 2 - pad
    badge_bottom = row_mid + th // 2 + pad
    draw.rounded_rectangle(
        [(x_left, badge_top), (x_left + tw + pad * 2, badge_bottom)],
        radius=4, fill=color,
    )
    _draw_hvc(draw, x_left + tw // 2 + pad, row_mid, text, font, TEXT_WHITE)


# ── Precompiled regexes ───────────────────────────────────────────────────────

_RE_GAP_MINSSEC = re.compile(r"(\d+):(\d+\.\d+)")
_RE_GAP_DECIMAL = re.compile(r"\d+(\.\d+)?")


# ── Time / gap helpers ────────────────────────────────────────────────────────

def _parse_gap_seconds(time_str: str) -> float | None:
    """Convert '+83.08' or '+1:23.456' to seconds. Returns None if unparseable."""
    s = time_str.strip().lstrip("+")
    m = _RE_GAP_MINSSEC.fullmatch(s)
    if m:
        return int(m.group(1)) * 60 + float(m.group(2))
    m = _RE_GAP_DECIMAL.fullmatch(s)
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


def _compute_dnf_threshold(results: list) -> float | None:
    """Return 4x the fastest best-lap time found in the results."""
    times = []
    for r in results:
        t = _parse_gap_seconds(r.best_lap)
        if t is not None:
            times.append(t)
    return 4 * min(times) if times else None


def _is_dnf(time_str: str, dnf_threshold: float | None) -> bool:
    if dnf_threshold is None:
        return False
    if not time_str or not time_str.startswith("+"):
        return False
    gap = _parse_gap_seconds(time_str)
    if gap is None:
        return False
    return gap > dnf_threshold


def _compute_quali_times(results: list) -> tuple[float | None, list[float | None]]:
    """Return (pole_time, [best_lap_seconds per result]) for qualifying."""
    times: list[float | None] = []
    for r in results:
        t = _parse_gap_seconds(r.best_lap)
        times.append(t)
    valid = [t for t in times if t is not None]
    pole_time = min(valid) if valid else None
    return pole_time, times


# ── Shared row elements ───────────────────────────────────────────────────────

def _draw_pos_box(draw: ImageDraw.ImageDraw, row_mid: int, pos: int,
                  dimmed: bool, fonts: dict) -> None:
    box_top = row_mid - POS_BOX_SIZE // 2
    box_bg  = POS_BOX_DNF_BG if dimmed else POS_BOX_BG
    box_fg  = POS_BOX_DNF_TEXT if dimmed else POS_BOX_TEXT
    # 2px drop shadow
    draw.rectangle(
        [(X_POS_BOX_LEFT + 2, box_top + 2),
         (X_POS_BOX_LEFT + POS_BOX_SIZE + 2, box_top + POS_BOX_SIZE + 2)],
        fill=(6, 6, 12),
    )
    draw.rectangle(
        [(X_POS_BOX_LEFT, box_top),
         (X_POS_BOX_LEFT + POS_BOX_SIZE, box_top + POS_BOX_SIZE)],
        fill=box_bg,
    )
    _draw_hvc(draw, X_POS_BOX_LEFT + POS_BOX_SIZE // 2, row_mid,
              str(pos), fonts["pos"], box_fg)


def _draw_stripe(draw: ImageDraw.ImageDraw, row_mid: int,
                 team_rgb: tuple[int, int, int]) -> None:
    """Team colour stripe with a soft glow halo on both sides."""
    stripe_top = row_mid - STRIPE_H // 2
    total_w    = STRIPE_W + STRIPE_GLOW_R * 2
    glow_x0    = X_STRIPE_LEFT - STRIPE_GLOW_R

    for dx in range(total_w):
        # Distance from nearest stripe edge (0 inside stripe, >0 in glow zone)
        dist_from_center = abs(dx - total_w // 2)
        dist_from_edge   = max(0, dist_from_center - STRIPE_W // 2)
        if dist_from_edge == 0:
            alpha = 1.0
        else:
            alpha = max(0.0, 1.0 - dist_from_edge / STRIPE_GLOW_R) * 0.28
        draw.line(
            [(glow_x0 + dx, stripe_top), (glow_x0 + dx, stripe_top + STRIPE_H)],
            fill=_blend(BG, team_rgb, alpha),
        )


def _draw_car_image(img: Image.Image, x: int, row_mid: int,
                    car_img: Image.Image) -> int:
    """Paste a car image scaled to CAR_IMG_H, vertically centered at row_mid.

    Returns the drawn width of the car image.
    """
    cw, ch = car_img.size
    new_h = CAR_IMG_H
    new_w = int(cw * new_h / ch)
    resized = car_img.resize((new_w, new_h), Image.LANCZOS)
    paste_y = row_mid - new_h // 2
    if resized.mode in ("RGBA", "LA"):
        img.paste(resized, (x, paste_y), resized)
    else:
        img.paste(resized, (x, paste_y))
    return new_w


def _draw_row_separator(draw: ImageDraw.ImageDraw, y: int,
                        right_pad: int = X_RIGHT_PAD) -> None:
    draw.line(
        [(X_LEFT_PAD, y + ROW_HEIGHT - 1), (right_pad, y + ROW_HEIGHT - 1)],
        fill=ROW_SEP, width=1,
    )


# ── Q1 session break ─────────────────────────────────────────────────────────

def _draw_q1_break(draw: ImageDraw.ImageDraw, y: int, fonts: dict,
                   right_pad: int = X_RIGHT_PAD) -> None:
    """Draw a session break divider labelled 'Q1 ELIMINATED'."""
    draw.line([(X_LEFT_PAD, y + 3), (right_pad, y + 3)], fill=Q1_SEP_COLOR, width=2)
    label_y = y + Q1_BREAK_H // 2 + 5
    _draw_vc(draw, X_DRIVER, label_y, "Q1 ELIMINATED", fonts["col_hdr"], TEXT_DIM)


# ── Race row ──────────────────────────────────────────────────────────────────

def _draw_race_row(draw: ImageDraw.ImageDraw, img: Image.Image, y: int, result,
                   dnf: bool, fonts: dict,
                   car_img: Image.Image | None = None) -> None:
    row_mid  = y + ROW_HEIGHT // 2
    team_rgb = get_team_color(result.team)

    penalty_str = getattr(result, "penalty", "")
    is_dsq = penalty_str.upper() == "DSQ"

    _draw_row_wash(draw, y, team_rgb)
    _draw_pos_box(draw, row_mid, result.position, dnf or is_dsq, fonts)
    _draw_stripe(draw, row_mid, team_rgb)

    _draw_vc_shadow(draw, X_DRIVER, row_mid, result.driver.upper(),
                    fonts["driver"], TEXT_WHITE)
    team_x = X_TEAM
    if car_img is not None:
        car_w = _draw_car_image(img, X_TEAM - 25, row_mid, car_img)
        team_x = X_TEAM - 25 + car_w + car_w // 2  # gap = half car width
    _draw_vc(draw, team_x, row_mid, result.team, fonts["team"], TEXT_GREY)
    if penalty_str:
        _draw_small_badge(draw, X_PENALTY_LEFT, row_mid,
                          penalty_str.upper(), PENALTY_RED, fonts["fl"])

    display_time = "DNF" if dnf else result.time
    time_color   = TEXT_DIM if (dnf or is_dsq) else TEXT_WHITE
    _draw_rc(draw, X_TIME_RIGHT, row_mid, display_time, fonts["time"], time_color)

    if result.fastest_lap:
        _draw_small_badge(draw, X_FL_LEFT, row_mid, "FL", FL_PURPLE, fonts["fl"])

    if getattr(result, "pole_position", False):
        _draw_small_badge(draw, X_PP_LEFT, row_mid, "PP", PP_GREEN, fonts["fl"])

    _draw_row_separator(draw, y)


# ── Qualifying row ────────────────────────────────────────────────────────────

def _draw_quali_row(draw: ImageDraw.ImageDraw, img: Image.Image, y: int, result,
                    fonts: dict, dnq: bool = False, effective_gap: str = "",
                    car_img: Image.Image | None = None,
                    two_col: bool = False,
                    canvas_w: int = CANVAS_WIDTH) -> None:
    row_mid  = y + ROW_HEIGHT // 2
    team_rgb = get_team_color(result.team)
    right_pad = canvas_w - 40

    penalty_str = getattr(result, "penalty", "")
    is_dsq = penalty_str.upper() == "DSQ"

    _draw_row_wash(draw, y, team_rgb, canvas_w=canvas_w)
    _draw_pos_box(draw, row_mid, result.position, dnq or is_dsq, fonts)
    _draw_stripe(draw, row_mid, team_rgb)
    driver_color = TEXT_GREY if (dnq or is_dsq) else TEXT_WHITE
    _draw_vc_shadow(draw, X_DRIVER, row_mid, result.driver.upper(),
                    fonts["driver"], driver_color)
    team_x = X_TEAM
    if car_img is not None:
        car_w = _draw_car_image(img, X_TEAM - 25, row_mid, car_img)
        team_x = X_TEAM - 25 + car_w + car_w // 2  # gap = half car width
    _draw_vc(draw, team_x, row_mid, result.team, fonts["team"], TEXT_GREY)

    if two_col:
        # Two-stage: Q1 column + Q2 column + GAP column
        if dnq:
            _draw_rc(draw, X_QUALI_Q1_RIGHT, row_mid, "DNQ", fonts["time"], TEXT_DIM)
        elif result.best_lap:
            _draw_rc(draw, X_QUALI_Q1_RIGHT, row_mid, result.best_lap,
                     fonts["time"], TEXT_WHITE)

        q2_lap = getattr(result, "q2_lap", "")
        if q2_lap:
            _draw_rc(draw, X_QUALI_Q2_RIGHT, row_mid, q2_lap,
                     fonts["time"], TEXT_WHITE)

        if penalty_str:
            _draw_small_badge(draw, X_QUALI_Q2_PENALTY_LEFT, row_mid,
                              penalty_str.upper(), PENALTY_RED, fonts["fl"])

        if effective_gap:
            gap_color = TEXT_DIM if is_dsq else TEXT_GREY
            _draw_rc(draw, X_QUALI_Q2_GAP_RIGHT, row_mid, effective_gap,
                     fonts["time"], gap_color)
    else:
        # Single-column: BEST LAP + GAP
        if dnq:
            _draw_rc(draw, X_QUALI_BEST_RIGHT, row_mid, "DNQ", fonts["time"], TEXT_DIM)
        elif result.best_lap:
            _draw_rc(draw, X_QUALI_BEST_RIGHT, row_mid, result.best_lap,
                     fonts["time"], TEXT_WHITE)

        if penalty_str:
            _draw_small_badge(draw, X_QUALI_PENALTY_LEFT, row_mid,
                              penalty_str.upper(), PENALTY_RED, fonts["fl"])

        if effective_gap:
            gap_color = TEXT_DIM if is_dsq else TEXT_GREY
            _draw_rc(draw, X_QUALI_GAP_RIGHT, row_mid, effective_gap,
                     fonts["time"], gap_color)

    _draw_row_separator(draw, y, right_pad=right_pad)


# ── Header drawing ────────────────────────────────────────────────────────────

LOGO_PAD = 8  # padding around league logo in header

def _draw_header(img: Image.Image, draw: ImageDraw.ImageDraw,
                 title: str, event_name: str, fonts: dict,
                 flag_img: Image.Image | None = None,
                 extra_cols: list[tuple[int, str]] | None = None,
                 team_x: int = X_TEAM,
                 logo_img: Image.Image | None = None,
                 canvas_w: int = CANVAS_WIDTH) -> None:
    """Draw gradient header, title, optional event subtitle, flag, col headers, divider."""
    right_pad = canvas_w - 40
    _draw_header_gradient(draw, canvas_w=canvas_w)

    title_y = TITLE_Y_WITH_EVENT if event_name else TITLE_Y_NO_EVENT
    _draw_vc(draw, X_LEFT_PAD, title_y, title, fonts["title"], TEXT_WHITE)

    if event_name:
        _draw_vc(draw, X_LEFT_PAD, EVENT_SUBTITLE_Y, event_name.upper(),
                 fonts["event"], TEXT_GREY)

    if flag_img is not None:
        fw, fh = flag_img.size
        new_h = FLAG_MAX_H
        new_w = int(fw * new_h / fh)
        flag_resized = flag_img.resize((new_w, new_h), Image.LANCZOS)
        if event_name:
            text_w = _text_w(draw, event_name.upper(), fonts["event"])
            flag_x = X_LEFT_PAD + text_w + 10
            flag_y = EVENT_SUBTITLE_Y - new_h // 2
        else:
            flag_x = right_pad - new_w
            flag_y = (HEADER_HEIGHT - new_h) // 2
        if flag_resized.mode in ("RGBA", "LA"):
            img.paste(flag_resized, (flag_x, flag_y), flag_resized)
        else:
            img.paste(flag_resized, (flag_x, flag_y))

    if logo_img is not None:
        lw, lh = logo_img.size
        max_logo_h = int((HEADER_HEIGHT - 2 * LOGO_PAD - 20) * 0.70)  # 30% smaller
        new_h = max_logo_h
        new_w = int(lw * new_h / lh)
        logo_resized = logo_img.resize((new_w, new_h), Image.LANCZOS)
        logo_x = right_pad - new_w
        logo_y = (HEADER_HEIGHT - new_h) // 2
        if logo_resized.mode in ("RGBA", "LA"):
            img.paste(logo_resized, (logo_x, logo_y), logo_resized)
        else:
            img.paste(logo_resized, (logo_x, logo_y))

    col_hdr_y = HEADER_HEIGHT - 12
    _draw_vc(draw, X_DRIVER, col_hdr_y, "DRIVER", fonts["col_hdr"], TEXT_DIM)
    _draw_vc(draw, team_x,   col_hdr_y, "TEAM",   fonts["col_hdr"], TEXT_DIM)

    if extra_cols:
        for x_right, label in extra_cols:
            _draw_rc(draw, x_right, col_hdr_y, label, fonts["col_hdr"], TEXT_DIM)

    # Header divider: faint glow line + sharp separator
    draw.line([(0, HEADER_HEIGHT - 3), (canvas_w, HEADER_HEIGHT - 3)],
              fill=(55, 45, 80), width=1)
    draw.line([(X_LEFT_PAD, HEADER_HEIGHT - 2), (right_pad, HEADER_HEIGHT - 2)],
              fill=ROW_SEP, width=1)


# ── Fastest-lap footer (race only) ────────────────────────────────────────────

def _draw_fl_footer(draw: ImageDraw.ImageDraw, y: int,
                    drivers: list[str], lap_time: str, fonts: dict) -> None:
    """Draw a single-row footer bar: purple dot · FASTEST LAP · driver(s) · time."""
    row_mid = y + FL_FOOTER_H // 2

    # Separator line at top
    draw.line([(X_LEFT_PAD, y), (X_RIGHT_PAD, y)], fill=ROW_SEP, width=1)

    # Purple dot
    dot_r = 5
    dot_x = X_LEFT_PAD + 10
    draw.ellipse([(dot_x - dot_r, row_mid - dot_r),
                  (dot_x + dot_r, row_mid + dot_r)], fill=FL_PURPLE)

    # "FASTEST LAP" label
    label_x = dot_x + dot_r + 10
    _draw_vc(draw, label_x, row_mid, "FASTEST LAP", fonts["event"], TEXT_WHITE)
    label_w = _text_w(draw, "FASTEST LAP", fonts["event"])

    # Driver name(s), comma-separated
    names = ", ".join(d.upper() for d in drivers)
    name_x = label_x + label_w + 20
    _draw_vc(draw, name_x, row_mid, names, fonts["time"], TEXT_GREY)

    # Lap time: 60px right of names, capped at x=800
    names_w = _text_w(draw, names, fonts["time"])
    time_x = min(name_x + names_w + 60, 800)
    _draw_vc(draw, time_x, row_mid, lap_time, fonts["time"], TEXT_WHITE)


# ── Public API ────────────────────────────────────────────────────────────────

def render_results(results: list, output_path: str, event_name: str = "",
                   flag_bytes: bytes | None = None,
                   car_images: dict[str, Image.Image] | None = None,
                   logo_bytes: bytes | None = None) -> None:
    """Generate the F1-style race classification PNG and save to output_path."""
    n = len(results)
    fonts = _fonts()

    flag_img = None
    if flag_bytes:
        flag_img = Image.open(BytesIO(flag_bytes)).convert("RGBA")

    logo_img = None
    if logo_bytes:
        logo_img = Image.open(BytesIO(logo_bytes)).convert("RGBA")

    dnf_threshold = _compute_dnf_threshold(results)

    # Collect fastest-lap info for footer
    fl_drivers = []
    fl_time = ""
    for r in results:
        if r.fastest_lap:
            fl_drivers.append(r.driver)
            if not fl_time and r.best_lap:
                fl_time = r.best_lap
    has_fl = bool(fl_drivers and fl_time)

    fl_footer_h = FL_FOOTER_H if has_fl else 0
    height = HEADER_HEIGHT + n * ROW_HEIGHT + fl_footer_h + FOOTER_PAD
    img = Image.new("RGB", (CANVAS_WIDTH, height), BG)
    draw = ImageDraw.Draw(img)

    team_hdr_x = X_TEAM
    if car_images:
        max_car_w = max(int(c.size[0] * CAR_IMG_H / c.size[1]) for c in car_images.values())
        team_hdr_x = X_TEAM - 25 + max_car_w + max_car_w // 2
    _draw_header(img, draw, "RACE RESULT", event_name, fonts, flag_img=flag_img,
                 extra_cols=[(X_TIME_RIGHT, "GAP")], team_x=team_hdr_x, logo_img=logo_img)

    for i, result in enumerate(results):
        row_y = HEADER_HEIGHT + i * ROW_HEIGHT
        dnf = _is_dnf(result.time, dnf_threshold) if i > 0 else False
        car = car_images.get(result.team) if car_images else None
        _draw_race_row(draw, img, row_y, result, dnf, fonts, car_img=car)

    if has_fl:
        _draw_fl_footer(draw, HEADER_HEIGHT + n * ROW_HEIGHT,
                        fl_drivers, fl_time, fonts)

    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("race-results", json.dumps({
        "mode": "race",
        "event": event_name,
        "drivers": [r.to_dict() for r in results],
    }))
    img.save(output_path, "PNG", pnginfo=pnginfo)
    print(f"Saved: {output_path}  ({CANVAS_WIDTH}x{height}px, {n} drivers)")


def render_qualifying(results: list, output_path: str, event_name: str = "",
                      flag_bytes: bytes | None = None,
                      two_stage: bool = True,
                      car_images: dict[str, Image.Image] | None = None,
                      logo_bytes: bytes | None = None) -> None:
    """Generate the F1-style qualifying classification PNG and save to output_path."""
    n = len(results)
    fonts = _fonts()

    flag_img = None
    if flag_bytes:
        flag_img = Image.open(BytesIO(flag_bytes)).convert("RGBA")

    logo_img = None
    if logo_bytes:
        logo_img = Image.open(BytesIO(logo_bytes)).convert("RGBA")

    # Detect two-column mode: two_stage AND at least one driver has q2_lap data
    two_col = two_stage and any(getattr(r, "q2_lap", "") for r in results)
    cw = CANVAS_WIDTH_2COL if two_col else CANVAS_WIDTH
    rpad = cw - 40

    # Q1 break: in two-col mode, break after the last Q2 driver;
    # in single-col mode, break at midpoint
    if two_col:
        q1_break_after = sum(1 for r in results if getattr(r, "q2_lap", ""))
        if q1_break_after >= n:
            q1_break_after = 0  # all drivers have Q2 — no break needed
    elif two_stage:
        q1_break_after = (n // 2 if n > 2 else 0)
    else:
        q1_break_after = 0

    extra_height = Q1_BREAK_H if q1_break_after > 0 else 0
    height = HEADER_HEIGHT + n * ROW_HEIGHT + extra_height + FOOTER_PAD
    img = Image.new("RGB", (cw, height), BG)
    draw = ImageDraw.Draw(img)

    # Compute times for gap/dnq logic
    pole_time, lap_times = _compute_quali_times(results)
    dnq_threshold = pole_time * 1.5 if pole_time is not None else None

    team_hdr_x = X_TEAM
    if car_images:
        max_car_w = max(int(c.size[0] * CAR_IMG_H / c.size[1]) for c in car_images.values())
        team_hdr_x = X_TEAM - 25 + max_car_w + max_car_w // 2

    if two_col:
        extra_cols = [(X_QUALI_Q1_RIGHT, "Q1"), (X_QUALI_Q2_RIGHT, "Q2"),
                      (X_QUALI_Q2_GAP_RIGHT, "GAP")]
    else:
        extra_cols = [(X_QUALI_BEST_RIGHT, "BEST LAP"), (X_QUALI_GAP_RIGHT, "GAP")]

    _draw_header(img, draw, "QUALIFYING RESULT", event_name, fonts, flag_img=flag_img,
                 extra_cols=extra_cols, team_x=team_hdr_x, logo_img=logo_img,
                 canvas_w=cw)

    for i, result in enumerate(results):
        if q1_break_after > 0 and i == q1_break_after:
            break_y = HEADER_HEIGHT + i * ROW_HEIGHT
            _draw_q1_break(draw, break_y, fonts, right_pad=rpad)
            row_y = break_y + Q1_BREAK_H
        elif q1_break_after > 0 and i > q1_break_after:
            row_y = HEADER_HEIGHT + i * ROW_HEIGHT + Q1_BREAK_H
        else:
            row_y = HEADER_HEIGHT + i * ROW_HEIGHT

        lap_t = lap_times[i]
        if lap_t is None:
            dnq = True
        elif dnq_threshold is not None and lap_t > dnq_threshold:  # type: ignore[operator]
            dnq = True
        else:
            dnq = False

        # Gap: in two-col mode, use pre-computed gap from parser (empty for Q1-eliminated)
        # In single-col mode, compute gap from best_lap times as before
        gap_str = getattr(result, "gap", "")
        if not two_col and not gap_str and i > 0 and not dnq:
            if pole_time is not None and lap_t is not None:
                gap_str = _format_gap(lap_t - pole_time)  # type: ignore[operator]

        car = car_images.get(result.team) if car_images else None
        _draw_quali_row(draw, img, row_y, result, fonts, dnq=dnq,
                        effective_gap=gap_str, car_img=car, two_col=two_col,
                        canvas_w=cw)

    pnginfo = PngImagePlugin.PngInfo()
    pnginfo.add_text("race-results", json.dumps({
        "mode": "qualifying",
        "event": event_name,
        "two_stage": two_col,
        "drivers": [r.to_dict() for r in results],
    }))
    img.save(output_path, "PNG", pnginfo=pnginfo)
    print(f"Saved: {output_path}  ({cw}x{height}px, {n} drivers)")

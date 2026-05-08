"""
Race Results Graphic Generator — Web App
Run with: python app.py
Opens automatically in your browser at http://localhost:5000
"""

import base64
import difflib
import glob
import os
import re
import sys
import tempfile
import threading
import webbrowser

import json
from PIL import Image, PngImagePlugin
from flask import Flask, jsonify, render_template, request

sys.path.insert(0, os.path.dirname(__file__))
from parser import DriverResult, QualifyingResult, parse_screenshots, parse_qualifying_screenshots
from penalties import apply_race_penalties, apply_quali_penalties, recalculate_race, recalculate_qualifying
from renderer import render_results, render_qualifying
from team_colors import (
    load_colors_raw, save_colors,
    list_presets, load_preset, save_preset,
)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024  # 50 MB

CARS_DIR = os.path.join(os.path.dirname(__file__), "cars")
os.makedirs(CARS_DIR, exist_ok=True)

LOGOS_DIR = os.path.join(os.path.dirname(__file__), "static", "logos")
PRESET_LOGOS = ["AL", "JL", "CL", "HL", "UL"]


# ── Shared helpers ─────────────────────────────────────────────────────────────

def _safe_filename(team_name: str) -> str:
    """Sanitize team name for use as a filename."""
    return re.sub(r'[<>:"/\\|?*]', '_', team_name.strip())


def _load_car_images(teams: list[str]) -> dict[str, Image.Image] | None:
    """Load car images for all teams. Returns None if any team is missing a car."""
    cars: dict[str, Image.Image] = {}
    for team in teams:
        safe = _safe_filename(team)
        matches = glob.glob(os.path.join(CARS_DIR, safe + ".*"))
        if not matches:
            return None
        cars[team] = Image.open(matches[0]).convert("RGBA")
    return cars


def _decode_base64_image(data: dict, key: str) -> bytes | None:
    """Decode optional base64 image from request JSON by key."""
    b64 = data.get(key, "")
    if not b64:
        return None
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    return base64.b64decode(b64)


def _known_team_names(preset: str | None = None) -> list[str]:
    """Canonical team names. If a preset name is given, returns just that preset's
    teams; otherwise the union of cars/ and team_colors.json."""
    if preset:
        try:
            return sorted(load_preset(preset).keys())
        except FileNotFoundError:
            pass  # fall through to global list
    names: set[str] = set()
    for path in glob.glob(os.path.join(CARS_DIR, "*")):
        names.add(os.path.splitext(os.path.basename(path))[0])
    try:
        with open(os.path.join(os.path.dirname(__file__), "team_colors.json"),
                  encoding="utf-8") as f:
            names.update(json.load(f).keys())
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return sorted(names)


def _canonicalize_team(name: str, known: list[str], threshold: float = 0.85) -> str:
    """If `name` is close to a known team, return the canonical spelling. Case-insensitive."""
    if not name or not known:
        return name
    if name in known:
        return name
    lower_map = {k.lower(): k for k in known}
    target = name.lower()
    if target in lower_map:
        return lower_map[target]
    matches = difflib.get_close_matches(target, lower_map.keys(), n=1, cutoff=threshold)
    return lower_map[matches[0]] if matches else name


def _save_uploads(files, tmpdir: str) -> list[str]:
    """Save uploaded FileStorage objects to tmpdir and return their paths."""
    paths = []
    for f in files:
        if f.filename:
            dest = os.path.join(tmpdir, f.filename)
            f.save(dest)
            paths.append(dest)
    return paths


# ── Routes ─────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/parse", methods=["POST"])
def parse_route():
    files = request.files.getlist("screenshots")
    if not files or all(f.filename == "" for f in files):
        return jsonify({"error": "No files uploaded"}), 400

    with tempfile.TemporaryDirectory() as tmpdir:
        paths = _save_uploads(files, tmpdir)
        try:
            results = parse_screenshots(paths)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    if not results:
        return jsonify({"error": "No race data found in the screenshots"}), 400
    known = _known_team_names(request.form.get("preset") or None)
    for r in results:
        r.team = _canonicalize_team(r.team, known)
    return jsonify({"drivers": [r.to_dict() for r in results]})


@app.route("/parse_qualifying", methods=["POST"])
def parse_qualifying_route():
    files = request.files.getlist("screenshots")
    if not files or all(f.filename == "" for f in files):
        return jsonify({"error": "No files uploaded"}), 400

    two_stage = request.form.get("two_stage", "false").lower() == "true"

    with tempfile.TemporaryDirectory() as tmpdir:
        paths = _save_uploads(files, tmpdir)
        try:
            results = parse_qualifying_screenshots(paths, two_stage=two_stage)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    if not results:
        return jsonify({"error": "No qualifying data found in the screenshots"}), 400
    known = _known_team_names(request.form.get("preset") or None)
    for r in results:
        r.team = _canonicalize_team(r.team, known)
    return jsonify({"drivers": [r.to_dict() for r in results]})


@app.route("/render", methods=["POST"])
def render_route():
    data = request.json
    if not data or "drivers" not in data:
        return jsonify({"error": "No driver data provided"}), 400

    try:
        results    = [DriverResult.from_dict(d) for d in data["drivers"]]
        event_name = data.get("event", "")

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name

        car_images = _load_car_images(list({r.team for r in results}))
        render_results(results, tmp_path, event_name=event_name,
                       flag_bytes=_decode_base64_image(data, "flag"),
                       car_images=car_images,
                       logo_bytes=_decode_base64_image(data, "logo"))

        with open(tmp_path, "rb") as f:
            png_bytes = f.read()
        os.unlink(tmp_path)

        return jsonify({"image": "data:image/png;base64," + base64.b64encode(png_bytes).decode()})

    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/render_qualifying", methods=["POST"])
def render_qualifying_route():
    data = request.json
    if not data or "drivers" not in data:
        return jsonify({"error": "No driver data provided"}), 400

    try:
        results    = [QualifyingResult.from_dict(d) for d in data["drivers"]]
        event_name = data.get("event", "")
        two_stage  = bool(data.get("two_stage", True))

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name

        car_images = _load_car_images(list({r.team for r in results}))
        render_qualifying(results, tmp_path, event_name=event_name,
                          flag_bytes=_decode_base64_image(data, "flag"),
                          two_stage=two_stage, car_images=car_images,
                          logo_bytes=_decode_base64_image(data, "logo"))

        with open(tmp_path, "rb") as f:
            png_bytes = f.read()
        os.unlink(tmp_path)

        return jsonify({"image": "data:image/png;base64," + base64.b64encode(png_bytes).decode()})

    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Load from PNG route ───────────────────────────────────────────────────────

@app.route("/load-png", methods=["POST"])
def load_png_route():
    """Extract embedded race-results metadata from a previously generated PNG."""
    if "file" not in request.files:
        return jsonify({"error": "No file uploaded"}), 400
    file = request.files["file"]
    try:
        img = Image.open(file.stream)
        meta = img.info.get("race-results")
        if not meta:
            return jsonify({"error": "This PNG has no embedded results data. Only images generated by this app can be reloaded."}), 400
        return jsonify(json.loads(meta))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Penalty route ──────────────────────────────────────────────────────────────

@app.route("/apply_penalties", methods=["POST"])
def apply_penalties_route():
    data = request.json
    if not data or "drivers" not in data:
        return jsonify({"error": "No driver data provided"}), 400
    try:
        mode = data.get("mode", "race")
        if mode == "qualifying":
            results   = [QualifyingResult.from_dict(d) for d in data["drivers"]]
            reordered = apply_quali_penalties(results)
        else:
            results   = [DriverResult.from_dict(d) for d in data["drivers"]]
            reordered = apply_race_penalties(results)
        return jsonify({"drivers": [r.to_dict() for r in reordered]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/recalculate", methods=["POST"])
def recalculate_route():
    data = request.json
    if not data or "drivers" not in data:
        return jsonify({"error": "No driver data provided"}), 400
    try:
        mode = data.get("mode", "race")
        if mode == "qualifying":
            results   = [QualifyingResult.from_dict(d) for d in data["drivers"]]
            reordered = recalculate_qualifying(results)
        else:
            results   = [DriverResult.from_dict(d) for d in data["drivers"]]
            reordered = recalculate_race(results, ref_time=data.get("ref_time", ""))
        return jsonify({"drivers": [r.to_dict() for r in reordered]})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── Preset logo route ─────────────────────────────────────────────────────────

@app.route("/logo/<name>", methods=["GET"])
def get_logo(name):
    if name not in PRESET_LOGOS:
        return jsonify({"error": "Unknown logo"}), 404
    path = os.path.join(LOGOS_DIR, f"{name}.png")
    if not os.path.isfile(path):
        return jsonify({"error": "Logo file not found"}), 404
    with open(path, "rb") as f:
        data = f.read()
    return jsonify({"image": "data:image/png;base64," + base64.b64encode(data).decode()})


# ── Team colour routes ─────────────────────────────────────────────────────────

@app.route("/colors", methods=["GET"])
def get_colors():
    return jsonify(load_colors_raw())


@app.route("/colors", methods=["POST"])
def post_colors():
    data = request.json
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400
    save_colors(data)
    return jsonify({"ok": True})


# ── Car image routes ──────────────────────────────────────────────────────────

@app.route("/cars", methods=["GET"])
def list_cars():
    """Return {team_name: true} for every team that has a car image."""
    cars = {}
    for path in glob.glob(os.path.join(CARS_DIR, "*")):
        name = os.path.splitext(os.path.basename(path))[0]
        cars[name] = True
    return jsonify(cars)


@app.route("/cars/<team_name>", methods=["POST"])
def upload_car(team_name: str):
    """Upload a car image for a team (multipart form file field 'car')."""
    f = request.files.get("car")
    if not f or not f.filename:
        return jsonify({"error": "No file provided"}), 400
    safe = _safe_filename(team_name)
    # Remove any existing car for this team
    for old in glob.glob(os.path.join(CARS_DIR, safe + ".*")):
        os.remove(old)
    ext = os.path.splitext(f.filename)[1] or ".png"
    dest = os.path.join(CARS_DIR, safe + ext)
    f.save(dest)
    return jsonify({"ok": True})


@app.route("/cars/<team_name>", methods=["DELETE"])
def delete_car(team_name: str):
    """Remove the car image for a team."""
    safe = _safe_filename(team_name)
    for old in glob.glob(os.path.join(CARS_DIR, safe + ".*")):
        os.remove(old)
    return jsonify({"ok": True})


# ── Preset routes ──────────────────────────────────────────────────────────────

@app.route("/presets", methods=["GET"])
def get_presets():
    return jsonify({"presets": list_presets()})


@app.route("/presets/<name>", methods=["GET"])
def get_preset(name: str):
    try:
        return jsonify(load_preset(name))
    except FileNotFoundError:
        return jsonify({"error": "Preset not found"}), 404


@app.route("/presets/<name>", methods=["PUT"])
def put_preset(name: str):
    data = request.json
    if not isinstance(data, dict):
        return jsonify({"error": "Expected a JSON object"}), 400
    save_preset(name, data)
    return jsonify({"ok": True})


# ── Launch ─────────────────────────────────────────────────────────────────────

def open_browser():
    webbrowser.open("http://localhost:5000")


if __name__ == "__main__":
    threading.Timer(1.5, open_browser).start()
    print("Race Results Graphic Generator")
    print("Opening at http://localhost:5000")
    print("Press Ctrl+C to stop.")
    app.run(debug=False, host="127.0.0.1", port=5000)

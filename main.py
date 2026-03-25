"""
Race Results Graphic Generator
================================
Converts Ultimate Racing 2D 2 result screenshots into an F1-style PNG graphic.

Usage
-----
  # Step 1 – parse screenshots to an editable JSON
  python main.py parse screen1.png [screen2.png ...] [-o results.json]

  # Step 2 – render the (optionally edited) JSON to a graphic
  python main.py render results.json [-o race_result.png] [--event "RACE NAME"]

  # One-shot (parse + render, optionally saving the JSON too)
  python main.py screen1.png [screen2.png ...] [-o race_result.png]
                 [--event "RACE NAME"] [--save-json results.json]

The intermediate results.json lets you fix any OCR errors before rendering:
  - wrong driver/team names
  - missing or incorrect times
  - fastest_lap flag (set true/false manually if needed)
"""

import argparse
import json
import sys
from pathlib import Path

from parser import DriverResult, parse_screenshots
from renderer import render_results


# ── JSON I/O ──────────────────────────────────────────────────────────────────

def results_to_json(results: list[DriverResult], event: str = "") -> dict:
    return {
        "event": event,
        "drivers": [r.to_dict() for r in results],
    }


def results_from_json(path: str) -> tuple[list[DriverResult], str]:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    drivers = [DriverResult.from_dict(d) for d in data.get("drivers", [])]
    event = data.get("event", "")
    return drivers, event


def save_json(results: list[DriverResult], event: str, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(results_to_json(results, event), f, indent=2)
    print(f"Saved JSON → {path}")


def print_results(results: list[DriverResult]) -> None:
    print(f"\n{'POS':>3}  {'DRIVER':<25} {'TEAM':<25} {'TIME':>12}  FL")
    print("-" * 74)
    for r in results:
        fl = "[FL]" if r.fastest_lap else ""
        print(f"{r.position:>3}  {r.driver:<25} {r.team:<25} {r.time:>12}  {fl}")
    print()


# ── Sub-commands ──────────────────────────────────────────────────────────────

def cmd_parse(args: argparse.Namespace) -> None:
    """Parse screenshots → results.json."""
    for p in args.screenshots:
        if not Path(p).exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            sys.exit(1)

    print("Parsing screenshots...")
    results = parse_screenshots(args.screenshots)

    if not results:
        print("Error: no race data found in screenshots.", file=sys.stderr)
        sys.exit(1)

    print_results(results)
    out = args.output or "results.json"
    save_json(results, "", out)
    print(f"Edit {out} to fix any OCR errors, then run:\n"
          f"  python main.py render {out} -o race_result.png")


def cmd_render(args: argparse.Namespace) -> None:
    """Render results.json → PNG graphic."""
    if not Path(args.json_file).exists():
        print(f"Error: file not found: {args.json_file}", file=sys.stderr)
        sys.exit(1)

    results, event_from_json = results_from_json(args.json_file)
    event = args.event if args.event is not None else event_from_json

    if not results:
        print("Error: no drivers found in JSON.", file=sys.stderr)
        sys.exit(1)

    print_results(results)
    out = args.output or "race_result.png"
    render_results(results, out, event_name=event)


def cmd_oneshot(args: argparse.Namespace) -> None:
    """Parse screenshots and immediately render the graphic."""
    for p in args.screenshots:
        if not Path(p).exists():
            print(f"Error: file not found: {p}", file=sys.stderr)
            sys.exit(1)

    print("Parsing screenshots...")
    results = parse_screenshots(args.screenshots)

    if not results:
        print("Error: no race data found in screenshots.", file=sys.stderr)
        sys.exit(1)

    print_results(results)

    if args.save_json:
        save_json(results, args.event or "", args.save_json)

    out = args.output or "race_result.png"
    render_results(results, out, event_name=args.event or "")


# ── Argument parser ───────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Generate an F1-style race results graphic from game screenshots.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    sub = p.add_subparsers(dest="command")

    # parse subcommand
    sp = sub.add_parser("parse", help="Parse screenshots to an editable JSON file")
    sp.add_argument("screenshots", nargs="+", help="Screenshot file paths (PNG/JPG)")
    sp.add_argument("-o", "--output", default=None, help="Output JSON path (default: results.json)")

    # render subcommand
    sr = sub.add_parser("render", help="Render an (edited) JSON file to a PNG graphic")
    sr.add_argument("json_file", help="Path to results JSON")
    sr.add_argument("-o", "--output", default=None, help="Output PNG path (default: race_result.png)")
    sr.add_argument("--event", default=None, help="Event name shown in header (overrides JSON)")

    # one-shot: no subcommand given, screenshots passed directly
    p.add_argument("screenshots", nargs="*", help="Screenshot file paths for one-shot mode")
    p.add_argument("-o", "--output", default=None, help="Output PNG path (default: race_result.png)")
    p.add_argument("--event", default=None, help="Event name shown in header")
    p.add_argument("--save-json", default=None, metavar="PATH",
                   help="Also save intermediate JSON to this path")

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "parse":
        cmd_parse(args)
    elif args.command == "render":
        cmd_render(args)
    else:
        # One-shot mode
        if not args.screenshots:
            parser.print_help()
            sys.exit(0)
        cmd_oneshot(args)


if __name__ == "__main__":
    main()

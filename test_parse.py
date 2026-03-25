"""Quick test: run parser on an image and print results."""
import sys
from parser import parse_single_screenshot

if len(sys.argv) < 2:
    print("Usage: python test_parse.py <image_path>")
    sys.exit(1)

results = parse_single_screenshot(sys.argv[1], verbose=True)
print(f"\n=== FINAL RESULTS: {len(results)} drivers ===")
for r in results:
    print(f"  P{r.position:2d}  {r.driver:25s}  {r.team:25s}  {r.time:12s}  {r.best_lap}")

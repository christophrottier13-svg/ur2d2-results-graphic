# UR2D2 Results Graphic Generator

Generate F1-style race and qualifying result graphics from **Ultimate Racing 2D 2** screenshots. Upload your in-game screenshots, review/edit the parsed data, and export a polished results image — ready to share with your league.

![Python](https://img.shields.io/badge/Python-3.10+-blue)
![Flask](https://img.shields.io/badge/Flask-3.0+-green)

## Features

- **OCR Screenshot Parsing** — Upload one or more game screenshots and automatically extract driver names, positions, times, and gaps using EasyOCR
- **Race & Qualifying Modes** — Full support for both race results and qualifying results (Q1/Q2)
- **Editable Results Table** — Review and correct any OCR mistakes before generating the graphic
- **Penalty Tool** — Apply time penalties to drivers and automatically recalculate positions and gaps
- **Recalculate Tool** — Reorder drivers by position and recalculate all gaps from the P1 time (race) or fastest Q2 time (qualifying), with one-click revert
- **Team Colors & Presets** — Customize team colors and save/load presets for different leagues or seasons
- **Fastest Lap & Pole Position** — Mark fastest lap and pole position indicators on the graphic
- **Multiple League Logos** — Built-in support for AL, CL, JL, and UL league logos

## Screenshots

> Add screenshots of the web interface and generated graphics here.

## Setup

### Requirements

- Python 3.10 or higher
- pip

### Installation

```bash
git clone https://github.com/christophrottier13-svg/ur2d2-results-graphic.git
cd ur2d2-results-graphic
pip install -r requirements.txt
```

### Usage

```bash
python app.py
```

The app opens automatically in your browser at **http://localhost:5000**.

1. Select **Race** or **Qualifying** mode
2. Upload one or more game result screenshots that show all participants in the session you are creating results for
3. Optionally add an event name, country flag, and league logo, then click **Parse**
4. Review and edit the parsed results table
5. Apply penalties or recalculate gaps if needed:
   - `+5s`, `+10s`, etc. — time penalties
   - `+3pos`, `+5pos`, etc. — grid/position penalties
   - `DSQ` — disqualification
   - Any other text is cosmetic only and will not affect the calculated results
6. At the bottom of the page, configure team colors and upload car images. These can be saved locally as presets. Ensure all team names match exactly — a typo will register as an unknown team. Car images only appear in the output if **every** team has one assigned, so a single typo will hide them all.
7. Click **Generate Graphic** to create the results image
8. After any change, use **Regenerate** to update the output. When you are happy with the result, download the generated PNG.

### Useful Tips

- **Screenshot framing** — Capture the full results table including headers, but avoid zooming out too far. Excessive zoom causes columns to merge; zooming in too close cuts off information.
- **Applying penalties** — After filling in all penalties, click **Apply Penalties** to process them. This can be reverted if further changes are needed. If you skip this step, the penalty labels will appear but the times and positions will remain unchanged.
- **Correcting OCR errors** — The OCR is not perfect and often makes small mistakes. When errors affect the pole sitter or race winner, correct the times, reorder positions manually, and press **Recalculate**. All gaps will be recomputed based on the difference between the original and corrected winning time. In the rare case where UR2D2 shows the wrong winner due to lag, enter the correct winning time for the actual winner, adjust positions, and recalculate.
- **Two-stage qualifying** — Formats like UL S23 require three input screenshots: two for the full Q1 grid and one for Q2. The program handles this well as long as Q2 has 9 or fewer drivers. If Q2 has 10+ drivers, consider uploading only the top 9 to reduce manual corrections.
- **Adding car files** — Duplicating the car class you want to pull the images from on UR2D2, pressing E and going into "Edit Class", and clicking on "Change sprites", gives you all 10 car files of that class at once to copy and rename for easier usage in your team template.

### CLI Mode

A command-line interface is also available for batch processing:

```bash
python main.py
```

## Tech Stack

- **Flask** — Web server and routing
- **EasyOCR** — Optical character recognition for screenshot parsing
- **Pillow** — Image rendering for the results graphic
- **OpenCV** — Image preprocessing for OCR accuracy

## License

This project is provided as-is for the UR2D2 community. Feel free to use and modify it for your league.

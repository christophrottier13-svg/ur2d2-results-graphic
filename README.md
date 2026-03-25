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
2. Upload one or more game result screenshots
3. Review and edit the parsed results table
4. Apply penalties or recalculate gaps if needed
5. Click **Generate Graphic** to create the results image
6. Download the generated PNG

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

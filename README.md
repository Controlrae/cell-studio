# Cell Studio

[한국어](README.ko.md)

A Windows desktop app that reads battery cycler raw data, computes voltage profiles, cycle metrics and dQ/dV, and writes
the result as an editable OriginLab project (`.opju`). The user interface is in Korean.

![Voltage profile tab with synthetic demo data](docs/images/01_voltage_profile.png)

*All screenshots show synthetic demo data, not measurements.*

## The problem

A cycler export is a long table of time, voltage and capacity. Before it becomes a figure, someone has to split it into charge and
discharge branches, work out per-cycle capacity and efficiency, normalise by mass or area, and rebuild the same graphs in
Origin for every cell. Mistakes along the way are easy to miss: a missing branch drawn as zero, a calculated current
taken for a measured one, or a C-rate based on an assumed 1C.

Cell Studio does these steps in one place, keeps the link back to the source rows, and says so when a value is calculated,
missing or not supported by the data.

## Features

- **Import** by drag and drop or folder selection. A parent folder can hold several cells; one that fails to load is marked and the rest continue.
- **Two raw-data layouts**
  - `ContinuationData.csv` with an optional `CycleData.csv` (no vendor name in the file, so the app reports the vendor as unconfirmed)
  - WonATech text reports, `<name>_DC.txt` and/or `<name>_CYC.txt` (cp949, tab separated). With only the `_CYC` summary, cycle metrics are shown and curves are not.
- **Column mapping view**: for each source column, the unit, the conversion and whether the value is measured, derived, reported by the instrument or absent.
- **Cycle metrics**: capacity, coulombic efficiency, retention, energy, mean and median voltage, hysteresis, CV share, estimated DCIR, capacity fade fit, and grouping of consecutive cycles by current.
- **dQ/dV** per branch with an adjustable voltage bin and Savitzky-Golay smoothing.
- **Normalisation** by active mass, electrode mass or area, using only values the user typed in.
- **Multi-cell overlay** and mean ± SD of discharge capacity.
- **Origin export**: one workbook per graph and native, editable plots, with adjustable page, axis, font, legend and colour settings.
- **Project files** store settings, source paths and SHA-256 fingerprints. Results are recalculated from the source on opening, and a changed source is reported.

| | |
|---|---|
| ![dQ/dV tab](docs/images/02_dqdv.png) | ![Rate capability tab](docs/images/03_rate_capability.png) |
| dQ/dV; discharge is negative by convention | Cycles grouped by current; C-rate labels appear because a 1C current was entered |
| ![Column mapping tab](docs/images/05_column_mapping.png) | ![Origin export tab](docs/images/04_origin_export.png) |
| Column mapping of a WonATech-format cell | Origin export settings and the planned graphs |

## Quick start

Windows, Python 3.11 or later (tested on 3.13.5).

```
run.bat
```

The first run creates `.venv` in this folder and installs `requirements.txt` into it. To open the synthetic demo cells directly:

```
run.bat examples
```

This loads four cells: one rate test in the CSV layout, and three in the WonATech layout, one of which has only a summary file.
`python examples/make_demo_data.py` regenerates the files from a fixed seed.

The Origin tab needs a licensed Origin installation. Everything else works without it.

## How it works

```mermaid
flowchart LR
  A[Raw files] --> B[parsers<br>detect, map columns, assign segments]
  B --> C[calculations<br>segments, cycle table, curves]
  C --> D[GraphSpec]
  D --> E[Matplotlib preview]
  D --> F[job.json]
  F --> G[Origin worker process<br>COM + LabTalk]
  G --> H[.opju, optional images]
```

```
cellstudio/
  models/        standard record schema, cell metadata, analysis settings
  parsers/       parser registry, continuation_csv.py, wonatech.py
  calculations/  core.py, plus defaults per electrode type
  origin/        preset, graph specification, COM worker, process runner
  projects/      project file, up-to-date check
  ui/            main window, widgets, background workers
examples/        synthetic demo data and its generator
tests/           pytest suite
tools/           GUI self-test, screenshots, Origin checks
```

A new format is added by subclassing `ParserBase` (`detect` and `parse`), calling `register()`, and importing the module in `parsers/__init__.py`.

## Design decisions

- **Origin runs in a separate process.** The GUI writes `job.json` and starts a worker, which opens its own Origin instance through COM. The GUI stays usable, and the job has a time limit and a cancel button.
- **An existing `.opju` is replaced only by a finished file.** The worker saves under a temporary name and then swaps it in. It reopens the saved project and compares the number of graph pages and plots with what was requested.
- **Missing values stay missing.** An absent branch gives NaN, a gap in the table and a warning, not zero and not a neighbouring cycle.
- **Calculated values are labelled.** If the file has no current column, current is derived from ΔQ/Δt and marked as calculated. C-rate appears only after the user defines 1C.
- **Instrument summary values are shown next to the calculated ones.** A difference raises a message and is not corrected.
- **dQ/dV keeps the recorded order.** Points are kept once the voltage has moved by at least one bin, and are never sorted by voltage, so a non-monotonic stretch stays visible and is reported.
- **Cycle numbers are not trusted as unique.** Each run of a cycle number gets an internal id, so restarted numbering does not merge two cycles.
- **One graph specification feeds both outputs.** The Matplotlib preview and the Origin worker read the same `GraphSpec`.

The calculation definitions are also shown in the app, under 분석 → 요약 · 정의.

## Testing

```
.venv\Scripts\python -m pytest tests -q
```

Last local run: **31 passed**, 0 failed, 0 skipped (Python 3.13.5, Windows 11). The tests use synthetic data only. They cover parsing of both layouts,
unit conversion, dQ/dV against curves with a known derivative, comparison with values read independently from the demo files, missing branches,
restarted cycle numbers, and saving and loading projects.

`tools/gui_selftest.py` drives the real main window with the demo cell. Without Origin, its last run passed all 17 checks.
With `--origin` it also creates an `.opju` file; that part was not run for this repository.

A GitHub Actions workflow is included in `.github/workflows/tests.yml`.

## Limitations

- Only the two layouts above are supported. There is no parser for Neware, Maccor, Arbin, BioLogic or LAND files.
- The development notes record Origin 2020 (9.7.0.185, 64-bit) as the version checked. Other versions are untested, and the automated tests do not cover the export.
- Transparent backgrounds and error bars are not supported in the Origin output. The SD values are written to the workbook.
- DCIR is an estimate from the voltage step after a rest and depends on the recording interval.
- Smoothing assumes evenly spaced points. After voltage binning the spacing is only approximately even.
- For WonATech files, the short interval before the first record of a branch is integrated with the first recorded voltage.
- Cancelling or timing out an Origin job also closes any other automation-started Origin instance that appeared after the job began.
- The UI is Korean only, and there is no installer.

## How it was built

The author, a battery researcher, set the requirements and directed the work. The code and documentation were written with Claude Code (AI-assisted development).

This public version was prepared from a private one. Tests that relied on unpublished measurement files were replaced with synthetic ones.

## License

Copyright (c) 2026 Jeong-Rae Jo. All rights reserved. Source is published for portfolio viewing; see [LICENSE](LICENSE).
Third-party libraries keep their own licences; see [THIRD_PARTY.md](THIRD_PARTY.md).

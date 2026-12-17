# Odd Hollow Shorts Factory

An automated production pipeline that turns one click into finished, 3D-animated YouTube Shorts: it finds trends, writes and critiques scripts, generates voice and music, renders the animation in Blender, checks its own output, and hands a human a ready-to-publish folder.

It runs the channel [Odd Hollow](https://www.youtube.com/@oddhollowtown) (launched December 2026).

> **This repository is a portfolio showcase, not the full engine.** It contains the orchestration, quality-control, learning and supervision layers, with their tests. The script-writing prompts, the Blender scene builder, the configuration and the asset library stay private, so the code here does not run on its own. Code and comments are in Spanish.

## What it does

One button in a local panel ("Hacer todo") starts a batch. From there the pipeline works unattended:

```mermaid
flowchart LR
    A[Weekly trend scan<br>YouTube Data API] --> B[Ideas]
    B --> C[Script<br>Claude writes validated JSON]
    C --> D[Critic + cold read<br>Claude decides, Gemini advises]
    D --> E[Shot list]
    E --> F[3D render<br>Blender, headless]
    F --> G[Voice, music, sound mix]
    G --> H[Automated checks<br>no AI]
    H --> I[Ready folder<br>video, cover, title, description]
    I --> J[Human reviews and publishes]
    J --> K[Channel analytics<br>read-only]
    K --> L[Learning loop]
    L --> B
```

A finished Short costs about 8 calls to Claude. Rendering, voice and sound run locally on a single gaming PC.

## How it is built to run without supervision

These are the parts published here.

| Area | Folder | What it handles |
|---|---|---|
| Batch orchestration | `src/fabrica/cola/` | Builds the batch, resumes half-finished videos first, retries a failed step twice, then marks the video as failed and moves on. Can be stopped and relaunched without repeating work. Waits by itself when the AI plan's usage runs out. |
| Automated quality checks | `src/fabrica/revision/` | Checks that use no AI: render and safe-zone review, continuity between shots, characters clipping through each other, pacing, voice clarity line by line, visual variety, and whether the main character reads on a phone screen. The folder also holds the helper model's review of finished videos. |
| Supervised helper model | `src/fabrica/gemini.py` | A second model (Gemini) reviews scripts and finished videos, but only as an advisor. It is called from a temporary folder holding only what it needs, never receives keys or the database, cannot approve anything alone, and is never a required step: if it is unavailable, the batch continues. |
| Learning loop | `src/fabrica/aprendizaje/` | Weekly lessons from results, controlled A/B variations (one variable at a time), and automatic changes that undo themselves if results get worse. |
| Channel analytics | `src/fabrica/canal/` | Read-only connection to the channel (OAuth with PKCE): statistics, retention analysis, progress toward monetization, and the decisions the factory takes from those numbers. |
| Trend scan | `src/fabrica/tendencias/` | Weekly search through the official YouTube API only, scoring each video against its own channel's median, plus a detector for new formats. Titles and descriptions are treated as data, never as instructions. |
| Data and housekeeping | `src/fabrica/datos/`, `ram.py`, `salud.py`, `mantenimiento.py` | SQLite storage with parameterized queries, a memory guard (one heavy task at a time), health checks that explain how to fix what failed, rotating logs and backups. |

## Operating rules

- **Nothing publishes by itself.** The pipeline stops at a ready folder; a person watches the video and uploads it.
- **Nothing starts by itself.** No schedule; it only works when the button is pressed.
- **The model writes data, the code builds.** Claude only returns JSON that is validated against a schema.
- **Every change is reversible.** Experiments are logged, measured against a baseline and rolled back when they lose.
- **Keys live in one place.** Secrets stay in a local `.env`; the helper model runs with a clean environment.
- **A backup runs at the start and end of every batch**, and a monthly dependency update rolls back if any check fails.

## Scope and numbers

- Full project: about 140 Python modules and 85+ test files. A single check script runs linting (ruff), type checking (pyright), tests with a coverage floor of 80%, and a dependency audit before every commit.
- Published here: 60 modules (about 10,700 lines) and 20 test files with 226 tests.
- Output: Shorts in three formats across 12 rotating worlds, plus 8 to 10 minute episodes and a weekly anthology.

## How it was made

I am a business analyst, not a software engineer. I designed the product, set the rules and acceptance checks, made the decisions and reviewed the output. The specification was developed with Claude, and the code was written by Claude Code (an AI coding agent) under my direction in December 2026.

Stack: Python 3.12, Blender (headless), ffmpeg, SQLite, Streamlit, YouTube Data and Analytics APIs, Claude, Gemini.

## License

© 2026 Samuel Rojas Sanchez. All rights reserved. This code is shared for portfolio review only and is not licensed for reuse.

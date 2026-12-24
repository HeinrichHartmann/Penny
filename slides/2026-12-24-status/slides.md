---
title: Penny — Status
date: 2026-12-24
---

# Penny — Status

Local-first personal finance on your bank's original CSV records

v0.3.0 · 2026-12-24

---

# Recent activity

- **Sep 2026**: `penny rules` CLI (#44), `penny classify` + richer transaction listing (branch `feat/classify-and-fingerprints`, not yet merged)
- **May 2026**: Activity heatmap, investment neutralization, pivot report (#41, #42)
- **Apr 2026**: v0.3.0, financial report command, README/UI gallery
- **Today**: project onboarded to cl9 (beads, wiki); no open beads issues
- ~3 months quiet before today

---

# Goal & where it stands

Goal: drop unchanged bank CSVs in → trustworthy, auditable reports, all on-device.

Works today:
- CSV import (Buchungstext, CAMT v8 formats), originals archived in vault
- Python rule-based classification, transfer neutralization
- Accounts, balance snapshots, reports, pivot, heatmaps
- Vue web UI + CLI; macOS DMG via GitHub Releases

---

# Gaps for a v1 / concerns

- Only 2 bank formats — coverage is the main limiter
- `account_hidden` entry documented as TODO in apply path
- Classify branch unmerged; many stale local/remote branches
- Few e2e tests (~8) beyond unit tests
- Architecture sound: vault = source of truth, SQLite rebuildable (ADR-010/012)

---

# How we measure success

- Owner's real monthly finances run through Penny without manual CSV fixes
- `penny db rebuild` reproduces identical state from vault
- High share of transactions auto-classified by rules
- `make test` + `make lint` green on master

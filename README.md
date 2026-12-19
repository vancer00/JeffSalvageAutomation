# JeffSalvageAutomation

A 100% in-house, zero-data-bleed workflow to speed up Michigan Salvage Vehicle Inspections (**TR-13A** pre-inspection and **TR-13B** post-inspection) on the State of Michigan portal.

See [PLAN.md](./PLAN.md) for the complete field-by-field architecture and phased roadmap.

## Privacy & In-House Guarantees

- **Zero external data bleed:** No cloud AI, no external OCR, no telemetry, no external CDNs.
- **Stateless GPU offload:** The RTX 4080 inference worker processes images strictly in RAM with zero uploaded images or PII ever written to disk (only PII-free operational page metadata is written to rotating local logs in `%LOCALAPPDATA%\JeffAutomationServer\logs`, viewable via the localhost-only `http://127.0.0.1:47822/monitor` dashboard).
- **Temporary local storage only:** Inspection PDFs and extracted case data live only in an ephemeral local session folder on Jeff's Windows PC and are purged upon completion or retention expiry.
- **Human-in-the-loop:** Jeff logs into the State portal normally, reviews extracted fields alongside cropped scan snippets, and submits every page himself.

## Repository Layout

### Runs on Jeff's Windows PC (Dell OptiPlex)
- `local-hub/` — Localhost FastAPI daemon (`127.0.0.1:47821`) handling PDF rendering, image alignment/cropping, WebSocket real-time sync, and temporary session purge.
- `desktop-app/` — Native Windows WebView2 companion app for batch PDF drops, split-screen review, and TR-13A ↔ receipt cross-checking.
- `browser-extension/` — Chrome/Edge Manifest V3 Side Panel synced live with the Local Hub, with a one-time point-and-click portal mapper and safe multi-page wizard filler (Stage A: 4 pages, Stage B: 7 pages).

### Runs on the LAN GPU PC (Ryzen 9 7950X + RTX 4080)
- `inference-worker/` — Stateless RAM-only FastAPI wrapper around Ollama (`Qwen3-VL-4B-Instruct`) for handwriting/printed extraction, red Control Number reading, and receipt parsing.

### Shared Across Both Machines
- `shared/` — Shared Pydantic schemas (Stage A/B, Receipt, Title, Officer Profile), offline ISO 3779 VIN validator + handwriting repair engine, ownership classifier, and date formatter.
- `ui/` — Shared React + TypeScript frontend components used by both the Desktop Companion App and Browser Extension Side Panel.
- `forms/` — Blank Michigan TR-13A / TR-13B template metadata & crop coordinates (strictly no filled forms or PII).
- `scripts/` — Setup and one-click launch scripts for Jeff's PC and the GPU PC, plus `build-release.ps1 -Version X.Y.Z -Notes "..." -Publish` to publish 1-click LAN updates to `%LOCALAPPDATA%\JeffAutomationServer\releases\`.
- `tests/` — Unit tests and a local mock 4-page / 7-page HTML portal for safe offline end-to-end testing.

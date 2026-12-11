# JeffAutomation — Final Aligned Architecture & Implementation Plan (v3)

A 100% in-house, zero-data-bleed workflow tailored to Jeff's **Michigan Salvage Vehicle Inspection process** (`TR-13A` Pre-Inspection + `TR-13B` Post-Inspection) on **one State of Michigan portal**, running as a **standalone portable Windows app + Chrome/Edge Side Panel extension** on his Dell OptiPlex backed by your same-LAN **Ryzen 9 7950X + RTX 4080** PC.

---

## 1. Locked-In Design Decisions (From Design Alignment)

| Decision Area | Locked-In Behavior |
| :--- | :--- |
| **1. Hardware & Scope** | Jeff uses **one Dell OptiPlex** (Windows). All his local settings, portal field mappings, and temporary shift files stay strictly on that machine. |
| **2. Distribution to Jeff** | **Standalone portable `JeffAutomation.exe` + `browser-extension.zip`** built automatically via **GitHub Releases** — Jeff needs **zero Python, Node, or Git** installed. |
| **3. App & Tray Lifecycle** | Jeff double-clicks `JeffAutomation.exe` to start his shift. Clicking `X` on the Desktop Companion window **minimizes to the System Tray** (keeping the Browser Extension connected). Clicking **End Shift & Quit** wipes all temp files and exits completely. |
| **4. Ephemeral Nightly Storage** | **No multi-day PII retention.** Stage A packets and Stage B (`TR-13B`) forms run as independent nightly batches; Stage A PDFs/receipts wipe once submitted or at **End Shift**, backed by an automatic **24-hour safety purge**. |
| **5. 4080 GPU PC Operations** | Runs as an auto-start background service on your LAN 4080 PC; `OLLAMA_KEEP_ALIVE=3m` unloads VRAM after 3 min idle (zero gaming impact); Jeff's PC sends **Wake-on-LAN** if asleep; degrades gracefully to manual side-by-side PDF viewing if powered off. |
| **6. Separate-PDF Ingestion** | Supports **both** dropping one vehicle's PDFs onto `+ New Case` (instant 1-vehicle grouping) **and** bulk batch drops (auto-grouping by VIN/Owner with a quick drag-to-assign tray for unmatched receipts), from either the Desktop App or Extension Side Panel. |
| **7. Receipt ↔ TR-13A Check** | **Lightweight side-by-side part-list match only:** lists parts extracted from receipts next to documented repairs on the `TR-13A` for quick visual eyeballing (no noisy compliance rule engine). |
| **8. Portal Wizard Filling** | Auto-detects active wizard page (`Stage A 1–4` or `Stage B 1–7`); offers manual **Fill Page** button + optional **Auto-fill on page load** toggle (with sequential execution for conditional fields). **Never** auto-clicks `Next` or `Submit`. |
| **9. Dates (`Stage B Page 2`)** | Safely parses US handwritten dates into canonical `YYYY-MM-DD` (showing human-readable `Dec 10, 2026` confirmation) and formats per mapped portal field (`DD-MM-YYYY`, `MM/DD/YYYY`, `MM-DD-YYYY`, or `YYYY-MM-DD`). |
| **10. Officer Static Profile** | Saves `Agency`, `Rank`, `Police Complaint Number`, and `Badge Number` locally, auto-filling every case with an inline per-case override on `Police Complaint Number` whenever needed. |
| **11. Stage A Page 4 DLN** | Deferred exact portal conditional layout until live portal mapping — schema models flexible DLN/PID fields (`has_dln`, `dln_state`, `applicant_dln`, `mi_dln`) so any Page 4 input layout maps cleanly without code changes. |
| **12. Form Templates & Crops** | Uses blank (zero-PII) `TR-13A` & `TR-13B` PDF templates for tuned prompts & exact handwriting crop previews (plus full-color RGB + red-channel isolation for the red `TR-13B` Control Number), and VLM dynamic bounding boxes for variable receipts/titles. |

---

## 2. Nightly Batch Workflow

```mermaid
flowchart LR
    subgraph SHIFT["Tonight's Shift on Jeff's Dell OptiPlex"]
        direction TB
        DROP["Drop Tonight's PDFs<br/>(Desktop App or Browser Side Panel)"]
        STAGE_A["Stage A Items (Pre-Inspection)<br/>• TR-13A + Receipts (or Title)<br/>• Side-by-side Receipt Parts vs TR-13A Repairs<br/>• 4-Page State Portal Wizard Filler"]
        STAGE_B["Stage B Items (Post-Inspection)<br/>• Standalone Scanned TR-13B<br/>• Red Control # + Handwritten Fields<br/>• 7-Page State Portal Wizard Filler"]
        WIPE["End Shift & Quit<br/>(Wipes All Local Temp PDFs/Crops/JSON<br/>+ 24h Auto-Purge Safety Net)"]

        DROP --> STAGE_A --> WIPE
        DROP --> STAGE_B --> WIPE
    end

    subgraph LAN_GPU["Your PC (7950X + RTX 4080 — Same Home LAN)"]
        direction TB
        WOL["Wake-on-LAN Listener"]
        WORKER["Stateless FastAPI Worker<br/>(RAM-Only, Auth Token, Zero Logs)"]
        OLLAMA["Ollama: Qwen2.5-VL-7B<br/>(Unloads VRAM after 3m idle)"]
        WORKER <--> OLLAMA
    end

    DROP -.->|"Auto WoL if Asleep"| WOL
    SHIFT <-->|"LAN HTTP (Auth Header)"| WORKER
```

---

## 3. Exact Field & Portal Page Specification

### Officer Static Profile (Configured Once Locally on Jeff's OptiPlex)
- **Officer's Agency** *(Stage A, Page 2)*
- **Officer's Rank** *(Stage A, Page 2)*
- **Police Complaint Number** *(Stage A, Page 2 — static default with inline per-case override)*
- **Officer's Badge Number** *(Stage B, Page 7)*

---

### Stage A — Pre-Inspection (`TR-13A` + `Receipts` or `Title`) → 4 Portal Pages

- **Side-by-Side Receipt Helper:** Displays a clean two-column list: **Repairs Documented on TR-13A** vs. **Parts Found on Attached Receipts** so Jeff can visually cross-check them in seconds.
- **Title Conditional:** Title PDFs are only included when no receipts/repairs are present (if included, VIN / Title # / Title State / Owner populate or cross-check automatically).

| Portal Page | Fields to Fill | Source / Intelligence |
| :--- | :--- | :--- |
| **Page 1** | Owner Name, Phone Number, **Ownership Type (`Business` / `Individual`)** | Extracted from TR-13A / Title; Ownership Type inferred from Owner Name (`LLC`, `Inc`, `Motors`, `Auto`, `Sales`, `Collision`, etc.) with 1-click toggle |
| **Page 2** | Officer's Agency, Officer's Rank, Police Complaint Number | Officer Static Profile (with per-case inline override for Complaint #) |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | Extracted & parsed into structured address components |
| **Page 4** | Vehicle VIN, Vehicle Title Number, Vehicle Title State, Mechanic Number, Applicant Has DLN (`Yes`/`No`), DLN/PID State, DLN / MI DLN field(s) | Offline ISO 3779 VIN check-digit + handwriting confusion repair (`5↔S`, `8↔B`, `2↔Z`, `0↔D`); flexible DLN field slots ready for portal mapping |

---

### Stage B — Post-Inspection (Standalone `TR-13B`) → 7 Portal Pages

- Runs completely standalone from the scanned `TR-13B` (no multi-day dependency on Stage A files).
- Aware of **computer-printed fields** (Complaint #, Fee, Owner Name, Title # & State, Public VIN, Inspection Address, Agency, Rank, plus top-right **Red Control Number**) vs. **Jeff's handwritten fields**.

| Portal Page | Fields to Fill | Source / Intelligence |
| :--- | :--- | :--- |
| **Page 1** | **Control Number** (red number, top-right of TR-13B) | Full-color 300 DPI crop + Pillow/NumPy red-channel enhancement (`R - max(G,B)`) |
| **Page 2** | Inspection Duration (min), Record Inspection Date, Dealer Number *(if available)*, Physical Inspection Duration (min), Physical Inspection Date, Inspection Fee *(printed)*, LEIN/NCIC Check Date | Canonical `YYYY-MM-DD` internal date with `Dec 10, 2026` UI confirmation; formatted per portal field mapping (`DD-MM-YYYY`, `MM/DD/YYYY`, etc.) |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | Printed on TR-13B |
| **Page 4** | Applicant First Name, Middle Name *(if available)*, Last Name, Has DLN (`Yes`/`No`), DLN State, DLN Number | Full name split cleanly into First / Middle / Last |
| **Page 5** | Has Public VIN Plate (`Yes`/`No`), Public VIN *(printed)*, Engine Number, Unibody/Secondary VIN *(if available)*, Frame/Secondary VIN, Transmission Number, VIN from Federal Certification Label | Cross-checks Public VIN ↔ Secondary/Frame/Fed Cert VINs + ISO 3779 check-digit validation |
| **Page 6** | Required to have Major Component Parts Labeling per Federal Motor Vehicle Theft Law (`Yes`/`No`), Free-form Comments | Handwritten checkbox + comments extraction |
| **Page 7** | Officer's Badge Number | Officer Static Profile default |

---

## 4. Packaging & Architecture Details

- **Lean Portable Executable (`JeffAutomation.exe`):**
  - Bundles `local-hub` (`FastAPI` + `Uvicorn` + `PyMuPDF` + `Pillow`/`NumPy`), `desktop-app` (`PyWebView` native Windows Edge WebView2 + `pystray` system tray icon), and the compiled `ui/dist` React frontend via **PyInstaller** (avoiding heavy OpenCV binaries so the release zip stays compact).
  - Binds strictly to `127.0.0.1:47821` and syncs the Desktop Window and Chrome/Edge Side Panel in real time over WebSocket.
- **Browser Extension (`browser-extension.zip`):**
  - Manifest V3 Side Panel extension compatible with both **Chrome** and **Edge**.
  - Includes the **Point-and-Click Wizard Mapper** (maps each of the 4 Stage A pages and 7 Stage B pages once locally on Jeff's PC, including page-detection anchors and per-field date format selectors) and sequential DOM filler (waiting briefly after Yes/No triggers so conditional inputs unlock cleanly before filling).
- **Automated GitHub Releases (`.github/workflows/release.yml`):**
  - Pushing a version tag (`v0.1.0`, `v0.2.0`, etc.) builds `JeffAutomation-OptiPlex.zip` (containing `JeffAutomation.exe` + ready-to-load `browser-extension/` folder) and publishes it straight to GitHub Releases on `vancer00/JeffSalvageAutomation`.

---

## 5. Phased Execution Roadmap

1. **Phase 1 — Core Schemas, VIN/Date/Ownership Engines & Unit Tests (`shared/` + `tests/unit/`)**
   - Build Pydantic v2 models for Officer Profile, Stage A (4 pages + lightweight receipt part-list), Stage B (7 pages), and unified Nightly Case state.
   - Build offline ISO 3779 VIN check-digit validator + handwriting confusion repairer + WMI year/make lookup.
   - Build Business-vs-Individual ownership classifier and safe US handwritten date parser/formatter with full `pytest` unit test coverage.
2. **Phase 2 — Blank Form Templates & Stateless RTX 4080 Inference Worker (`forms/` + `inference-worker/`)**
   - Ingest blank `TR-13A` and `TR-13B` layouts (once provided) to lock in field crop coordinates (including top-right red Control Number region).
   - Build the RAM-only FastAPI + Ollama (`Qwen2.5-VL-7B`) service with `OLLAMA_KEEP_ALIVE=3m`, shared-secret LAN auth, zero-PII logging, two-pass zoom re-read, and Windows auto-start background script.
3. **Phase 3 — Local Hub, Wake-on-LAN & Shared React UI (`local-hub/` + `ui/` + `desktop-app/`)**
   - Build the `127.0.0.1:47821` daemon with single-case & bulk multi-PDF ingestion, PyMuPDF full-color rendering + Pillow red-channel crops, Wake-on-LAN packet sender, WebSocket sync, and **End Shift / 24h auto-purge**.
   - Build the shared React + TypeScript UI (Case Queue, Cropped Handwriting Verification Strip, Side-by-Side Receipt Part List, Officer Profile settings) and `PyWebView` + system-tray wrapper (`X` → minimize to tray; `End Shift & Quit` → wipe & exit).
4. **Phase 4 — Chrome/Edge Side Panel Extension & Mock Portal (`browser-extension/` + `tests/mock-portal/`)**
   - Build the MV3 Side Panel synced live with `127.0.0.1:47821` (including PDF drag-and-drop right inside the sidebar).
   - Build the Point-and-Click Wizard Mapper, wizard step auto-detector, sequential conditional DOM filler, and optional **Auto-fill on page load** toggle.
   - Build a local offline 4-page + 7-page mock State portal to test every field type end-to-end safely.
5. **Phase 5 — Portable `.exe` Build & GitHub Releases Pipeline (`.github/workflows/` + `scripts/`)**
   - Configure PyInstaller packaging + GitHub Actions release workflow producing `JeffAutomation-OptiPlex.zip` (`JeffAutomation.exe` + `browser-extension/`).
   - Provide quick setup scripts for your 4080 PC and a 1-page quick-start sheet for Jeff's OptiPlex.

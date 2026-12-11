# JeffAutomation — Architecture & Implementation Plan (v2)

A 100% in-house, zero-data-bleed workflow built around Jeff's exact **two-stage Michigan Salvage Vehicle Inspection process** (`TR-13A` Pre-Inspection + `TR-13B` Post-Inspection) on **one State of Michigan portal**, running on his Windows OptiPlex and your same-LAN **Ryzen 9 7950X + RTX 4080** PC.

---

## 1. Real-World Workflow Mapped End-to-End

```mermaid
flowchart TD
    subgraph STAGE1["Stage 1: Pre-Inspection (Before Seeing Vehicle)"]
        A_IN["Separate PDFs Dropped<br/>(TR-13A + Receipts, or Title if no repairs)"]
        A_AI["4080 VLM Extraction (RAM-only)<br/>• Parse TR-13A & Title<br/>• Parse Receipts (seller, part, donor VIN/inv #)<br/>• Infer Business vs Individual ownership<br/>• Validate VIN + check digit"]
        A_XCHK["Automated Cross-Check<br/>TR-13A documented repairs ↔ Attached Receipts"]
        A_WEB["State Portal — Stage A Wizard (4 Pages)<br/>One-click Fill Page 1 → 4 + Officer Static Defaults"]
        B_GEN["State Portal Generates Printed TR-13B"]

        A_IN --> A_AI --> A_XCHK --> A_WEB --> B_GEN
    end

    GAP["In-Person Physical Inspection<br/>(Typically 2–7 days later)<br/>Jeff handwrites inspection fields onto printed TR-13B"]
    B_GEN --> GAP

    subgraph STAGE2["Stage 2: Post-Inspection (After Inspecting Vehicle)"]
        B_IN["Scanned TR-13B PDF Dropped<br/>(Auto-links to open Stage 1 case by VIN)"]
        B_AI["4080 VLM Extraction (RAM-only)<br/>• Full-color RGB crop for Red Control #<br/>• Printed + handwritten field extraction<br/>• Cross-check all VIN fields & date formats"]
        B_WEB["State Portal — Stage B Wizard (7 Pages)<br/>One-click Fill Page 1 → 7 + Officer Badge #"]
        PURGE["Mark Complete → Purge Local Temp Files"]

        B_IN --> B_AI --> B_WEB --> PURGE
    end

    GAP --> B_IN
```

---

## 2. Exact Field & Portal Page Specification

### Officer Static Profile (Configured Once Locally on Jeff's PC)
Stored in local app settings (no PII from inspections); auto-filled whenever needed and editable per-case if an exception arises:
- **Officer's Agency** *(Stage A, Page 2)*
- **Officer's Rank** *(Stage A, Page 2)*
- **Police Complaint Number** *(Stage A, Page 2)*
- **Officer's Badge Number** *(Stage B, Page 7)*

---

### Stage A — Pre-Inspection (`TR-13A` + `Receipts` or `Title`) → 4 Portal Pages

**Document Rules:**
- Forms, receipts, and titles arrive as **separate PDFs**.
- **Receipts** are submitted when repairs are documented on the TR-13A → app runs a **Repair-to-Receipt Reconciliation Checklist** (matching every documented repair/major component part on the TR-13A to an attached receipt's part description, seller info, and donor VIN/invoice #).
- **Vehicle Title** is downloaded when no receipts are submitted and no repairs are indicated on the TR-13A (if provided alongside TR-13A, its VIN / Title # / Title State / Owner are cross-checked against TR-13A).

| Portal Page | Fields to Fill | Source / Intelligence |
| :--- | :--- | :--- |
| **Page 1** | Owner Name, Phone Number, **Ownership Type (`Business` / `Individual`)** | Extracted from TR-13A / Title; Ownership Type inferred from Owner Name (`LLC`, `Inc`, `Motors`, `Auto`, `Sales`, `Collision`, etc.) with 1-click toggle |
| **Page 2** | Officer's Agency, Officer's Rank, Police Complaint Number | Static Officer Profile defaults |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | Extracted & parsed from TR-13A / Title into structured address fields |
| **Page 4** | Vehicle VIN, Vehicle Title Number, Vehicle Title State, Mechanic Number, Applicant Has DLN (`Yes`/`No`), DLN/PID State (if Yes), **MI Driver's License Number** | Extracted from TR-13A / Title; VIN validated via ISO 3779 check-digit + WMI decoder |

---

### Stage B — Post-Inspection (`TR-13B`) → 7 Portal Pages

**Document Characteristics:**
- **Computer-printed on TR-13B:** Complaint Number, Inspection Fee, Owner's Name, Title Number & Issuing State, Public VIN, Inspection Address, Police Agency, Police Rank, plus **Red Control Number** (top-right corner).
- **Handwritten by Jeff on inspection day:** Durations, dates, dealer #, applicant DLN info, engine/unibody/frame/transmission/federal cert label VINs, theft-law Y/N, free-form comments.

| Portal Page | Fields to Fill | Source / Intelligence |
| :--- | :--- | :--- |
| **Page 1** | **Control Number** (red number, top-right of TR-13B) | Full-color 300 DPI crop + red-channel isolation (`R - max(G,B)`) for high accuracy |
| **Page 2** | Inspection Duration (min), Record Inspection Date (`DD-MM-YYYY`), Dealer Number *(if available)*, Physical Inspection Duration (min), Physical Inspection Date (`DD-MM-YYYY`), Inspection Fee *(printed)*, LEIN/NCIC Check Date (`DD-MM-YYYY`) | Handwritten + printed; unambiguous date parser shows human-readable confirmation (e.g. `10 Dec 2026 → 10-12-2026`) to prevent `MM/DD` vs `DD/MM` swaps |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | Printed on TR-13B (cross-checked with Stage A address if linked) |
| **Page 4** | Applicant First Name, Middle Name *(if available)*, Last Name, Has DLN (`Yes`/`No`), DLN State, DLN Number | Handwritten/printed name split cleanly into First/Middle/Last |
| **Page 5** | Has Public VIN Plate (`Yes`/`No`), Public VIN *(printed)*, Engine Number, Unibody/Secondary VIN *(if available)*, Frame/Secondary VIN, Transmission Number, VIN from Federal Certification Label | Cross-checks Public VIN ↔ Secondary/Frame/Fed Cert VINs + ISO 3779 check-digit repair suggestions |
| **Page 6** | Required to have Major Component Parts Labeling per Federal Motor Vehicle Theft Law (`Yes`/`No`), Free-form Comments | Handwritten checkbox + comments extraction |
| **Page 7** | Officer's Badge Number | Static Officer Profile default |

---

## 3. System Architecture (Same-LAN, Zero Data Bleed)

```mermaid
flowchart LR
    subgraph OPTIPLEX["Jeff's Windows PC (Dell OptiPlex)"]
        direction TB
        DESKTOP["Desktop Companion App<br/>(Native Windows WebView2 Window)"]
        EXT["Chrome/Edge Extension<br/>(Side Panel + Content Script)"]
        HUB["Local Hub Daemon<br/>127.0.0.1:47821 (FastAPI + WS)"]
        TEMP["Temporary Local Session Store<br/>(Auto-Purged on Complete / Retention Expiry)"]
        PORTAL["State of Michigan Portal<br/>(Stage A 4-Page & Stage B 7-Page Wizards)"]

        DESKTOP <-->|"HTTP + WebSocket Sync"| HUB
        EXT <-->|"HTTP + WebSocket Sync"| HUB
        HUB <--> TEMP
        EXT <-->|"Fill / Verify / Map DOM"| PORTAL
    end

    subgraph GPU_PC["Your PC (Ryzen 9 7950X + RTX 4080 — Same Home LAN)"]
        direction TB
        WORKER["Stateless Inference Worker<br/>(FastAPI, RAM-only, Shared Auth Token)"]
        VLM["Local Vision Model<br/>(Ollama + Qwen2.5-VL-7B)"]
        WORKER <--> VLM
    end

    HUB <-->|"Local Home LAN Only<br/>(Auth Header, Zero External Egress)"| WORKER
```

### Shared Local Hub = Instant Desktop + Extension Sync
- Jeff can drop PDFs into **either** the **Desktop Companion App** **or** the **Chrome/Edge Side Panel Extension** (and optionally a watched desktop inbox folder).
- Both UIs share one React + TypeScript codebase and connect over `127.0.0.1:47821` (HTTP + WebSocket). Any uploaded PDF, edited VIN digit, receipt match check, or completed page updates **both windows in real time**.

---

## 4. Handling Separate PDFs & the 2–7 Day Gap Safely

### A. Multi-PDF Case Ingestion UX
Because `TR-13A`, `Receipts`, and `Title` are separate PDFs (and parts receipts usually list the *donor* vehicle's VIN rather than the rebuilt vehicle's VIN):
1. **Per-Case Drop (Fastest & Cleanest):** Click **+ New Inspection** (or drop a vehicle's folder/selected files onto a single case card) → the app auto-classifies each PDF (`TR-13A`, `Receipt`, `Title`, `TR-13B`) and pairs them into one vehicle case immediately.
2. **Batch Drop with Smart Grouping:** Drop a pile of PDFs → `TR-13A`, `Title`, and `TR-13B` auto-group by Vehicle VIN; any `Receipt` PDFs that can't be auto-linked by owner/shop name appear in an "Unassigned Receipts" tray for 1-click assignment to a case.
3. **Auto-Link Stage B:** When Jeff drops a scanned `TR-13B` days later, the hub reads its printed Public VIN / Owner Name and automatically attaches it to the matching `Awaiting Inspection` case (or creates a standalone Stage B case if none exists).

### B. Temporary Local Storage & Zero-Bleed Lifecycle
- **Zero External Bleed:** Extension `host_permissions` limited strictly to `http://127.0.0.1:47821/*` and the single State portal origin; Local Hub talks *only* to your LAN 4080 IP; no cloud APIs, no telemetry, no external fonts/CDNs.
- **Zero Disk Storage on 4080 PC:** The inference worker runs strictly in RAM, disables request/body logging, and writes zero files to disk.
- **Smart Temporary Retention on OptiPlex:**
  - Active temp files live only in `%LOCALAPPDATA%\JeffAutomation\session\`.
  - **Completed cases (Stage B done):** One-click **"Complete & Wipe Case"** immediately deletes all PDFs, rendered PNGs, crops, and JSON for that vehicle (optional auto-wipe upon Stage B completion).
  - **Open Stage A cases (waiting 2–7 days for inspection):** Kept temporarily so Stage B auto-links smoothly, with a configurable safety auto-purge (default **14 days**) plus an anytime **"Purge All Local Data"** emergency/end-of-week button.

---

## 5. Technical Highlights for Accuracy

1. **Full-Color RGB Pipeline (Never Grayscale-First):** Preserves the **red Control Number** on TR-13B; OpenCV extracts both the raw RGB crop and a red-ink enhanced crop (`R - max(G,B)`) for top-tier recognition.
2. **Two-Pass 4080 Vision Extraction:**
   - **Pass 1:** Full-page structured JSON extraction tailored to document type (`TR-13A`, `TR-13B`, `Receipt`, `Title`).
   - **Pass 2 (Targeted Zoom):** Automatically zooms in at 300 DPI on critical/low-confidence strips (red Control #, 17-char VINs, Mechanic #, DLN, handwritten dates) if any validation rule flags an issue.
3. **Cropped Handwriting Verification Strip:** Every extracted field displays the **cropped image snippet from the scan** right beside the text box in both the Desktop App and Browser Side Panel, so Jeff verifies uncertain characters in 2 seconds without opening the PDF.
4. **VIN & Date Guardrails:**
   - Offline ISO 3779 VIN check-digit validation + WMI Year/Make decode + handwriting confusion repair (`5↔S`, `8↔B`, `2↔Z`, `0↔D`, `4↔A`, `6↔G`) across Public VIN, Secondary/Unibody/Frame VINs, and Federal Cert Label VIN.
   - Strict `DD-MM-YYYY` formatter with human-readable month preview (`10 Dec 2026`) so Michigan handwritten `MM/DD/YY` dates are converted accurately without silent day/month swaps.
5. **Point-and-Click Wizard Mapper for the State Portal:**
   - One-time visual picker inside the extension maps the 4 Stage A pages and 7 Stage B pages right on Jeff's PC (no portal URLs, HTML, or logins ever leave his computer).
   - Supports text inputs, dropdowns (States, Unit Type), Yes/No radio buttons, checkboxes, and textareas, firing native DOM events (`input`, `change`, `blur`). **Never auto-clicks Submit.**

---

## 6. Project Structure (`C:\code\JeffAutomation`)

```text
C:\code\JeffAutomation\
├── PLAN.md                      # This architecture & implementation plan
├── shared/                      # Pydantic schemas (Stage A/B, Receipt, Title, Profile), VIN validator, date parser
├── forms/                       # Blank TR-13A / TR-13B template metadata & crop coordinates (no PII)
├── inference-worker/            # Stateless FastAPI + Ollama (Qwen2.5-VL-7B) worker for 7950X+4080 PC
├── local-hub/                   # FastAPI localhost daemon (PyMuPDF, OpenCV align/red-crop, WS sync, purge)
├── ui/                          # Shared React + TypeScript UI (Case Queue, Receipt Cross-Check, Review Strip)
├── desktop-app/                 # Native Windows WebView2 launcher + tray app
└── browser-extension/           # Chrome/Edge MV3 Side Panel + 4-Page/7-Page Wizard Filler & Mapper
```

---

## 7. Phased Implementation Plan

1. **Phase 1 — Core Schemas, VIN/Date Engines & Project Scaffold**
   - Scaffold `C:\code\JeffAutomation`.
   - Implement exact Stage A (4-page) and Stage B (7-page) data models, Business-vs-Individual ownership classifier, offline VIN check-digit + repair engine, and `DD-MM-YYYY` date normalizer with unit tests.
2. **Phase 2 — Stateless RTX 4080 Inference Worker**
   - Build `inference-worker/` around Ollama (`Qwen2.5-VL-7B`) with RAM-only handling, LAN auth token, auto page classifier (`TR-13A`, `TR-13B`, `Receipt`, `Title`), red Control Number crop booster, and Receipt-to-TR-13A repair matcher.
   - Verify extraction accuracy and speed on synthetic/blank test forms (zero real PII).
3. **Phase 3 — Local Hub & Desktop Companion App**
   - Build `local-hub/` (`127.0.0.1:47821`) with multi-PDF case ingestion, PyMuPDF full-color rendering, WebSocket live sync, Officer Static Profile settings, and temporary retention/purge controls.
   - Build the native Windows WebView2 Desktop Companion App with split-screen review, Receipt ↔ TR-13A cross-check view, and cropped handwriting thumbnails.
4. **Phase 4 — Chrome/Edge Side Panel Extension (1 State Portal)**
   - Build the MV3 Side Panel synced live with the Local Hub (accepting PDF drops identically to the Desktop App).
   - Build the **Point-and-Click Wizard Mapper** and **Safe Page Filler** for all 4 Stage A pages + 7 Stage B pages (handling text, dropdowns, Yes/No radios, and textareas).
5. **Phase 5 — Polish, Mock End-to-End Test & One-Click Launch**
   - Create a local mock 4-page / 7-page HTML wizard to test every single field fill end-to-end before touching the real State portal.
   - Package a one-click Windows launcher for Jeff and walk through the 5-minute one-time field mapping on the real State portal.

---

## 8. Two Tiny Clarifications Before We Start Building

1. **MI Driver's License Number on Stage A Page 4:** You mentioned *"Yes/No if the individual applying for the inspection has a DLN, if they do we need to know what state of DLN/PID they're applying from, and always the MI Drivers License number."* Just to make sure we model those fields right: when the applicant is from *out of state* (or selects "No" to DLN), whose **MI Driver's License Number** goes in that last field (is it the applicant's DLN/PID, the mechanic's, or Jeff's static MI DLN)?
2. **Date Format on Stage B Page 2:** You wrote `(DD-MM-YYYY)` for the three dates — does the State portal strictly require **Day-Month-Year** (`DD-MM-YYYY`), or did you mean **Month-Day-Year** (`MM-DD-YYYY`)? (We'll make the output format a 1-click setting either way, just want to set the right default!)

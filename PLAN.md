# JeffAutomation — Final Aligned Architecture & Implementation Plan (v3.1 — Verified Against Blank TR-13A & TR-13B)

A 100% in-house, zero-data-bleed workflow tailored to Jeff's **Michigan Salvage Vehicle Inspection process** (`TR-13A Rev. 08/26` Pre-Inspection + `TR-13B 4/17` Post-Inspection) on **one State of Michigan portal**, running as a **standalone portable Windows app + Chrome/Edge Side Panel extension** on his Dell OptiPlex backed by your same-LAN **Ryzen 9 7950X + RTX 4080** PC.

---

## 1. Locked-In Design Decisions

| Decision Area | Locked-In Behavior |
| :--- | :--- |
| **1. Hardware & Scope** | Jeff uses **one Dell OptiPlex** (Windows). All his local settings, portal field mappings, and temporary shift files stay strictly on that machine. |
| **2. Distribution to Jeff** | **Standalone portable `JeffAutomation.exe` + `browser-extension.zip`** built automatically via **GitHub Releases** — Jeff needs **zero Python, Node, or Git** installed. |
| **3. App & Tray Lifecycle** | Jeff double-clicks `JeffAutomation.exe` to start his shift. Clicking `X` on the Desktop Companion window **minimizes to the System Tray** (keeping the Browser Extension connected). Clicking **End Shift & Quit** wipes all temp files and exits completely. |
| **4. Ephemeral Nightly Storage** | **No multi-day PII retention.** Stage A packets and Stage B (`TR-13B`) forms run as independent nightly batches; Stage A PDFs/receipts wipe once submitted or at **End Shift**, backed by an automatic **24-hour safety purge**. |
| **5. 4080 GPU PC Operations** | Runs as an auto-start background service on your LAN 4080 PC; `OLLAMA_KEEP_ALIVE=3m` unloads VRAM after 3 min idle (zero gaming impact); Jeff's PC sends **Wake-on-LAN** if asleep; degrades gracefully to manual side-by-side PDF viewing if powered off. |
| **6. Separate-PDF Ingestion** | Supports **both** dropping one vehicle's PDFs onto `+ New Case` (instant 1-vehicle grouping) **and** bulk batch drops (auto-grouping by VIN/Owner with a quick drag-to-assign tray for unmatched receipts), from either the Desktop App or Extension Side Panel. |
| **7. Receipt ↔ TR-13A Check** | **Lightweight side-by-side part-list match only:** lists parts extracted from receipts next to documented repairs (`Part 2` narrative + `Part 3` 10-row Major Component Parts table) on the `TR-13A` for quick visual eyeballing. |
| **8. Portal Wizard Filling** | Auto-detects active wizard page (`Stage A 1–4` or `Stage B 1–7`); offers manual **Fill Page** button + optional **Auto-fill on page load** toggle (with sequential execution for conditional fields). **Never** auto-clicks `Next` or `Submit`. |
| **9. Dates (`Stage B Page 2`)** | **Confirmed:** State portal expects `DD-MM-YYYY` (set as default). Safely parses US handwritten dates into canonical `YYYY-MM-DD` (showing human-readable `Dec 10, 2026` confirmation) and formats per mapped portal field (`DD-MM-YYYY` default, with `MM/DD/YYYY`, `MM-DD-YYYY`, or `YYYY-MM-DD` selectable). |
| **10. Officer Static Profile** | Saves `Agency`, `Rank`, `Police Complaint Number`, `Badge Number` (plus optional `SVI Number` & `Telephone Number`) locally, auto-filling every case with an inline per-case override on `Police Complaint Number`. |
| **11. Stage A Page 4 DLN** | **Confirmed:** Every applicant provides a Driver's License or State ID (PID)—**even for Business ownership** (an individual representative's DLN/PID is still submitted). Combined Owner+DLN splitter always extracts DLN/PID regardless of `Business` vs. `Individual` status (`has_dln=True` whenever present, defaulting state to `MI` for `[A-Z]\d{12}`). |
| **12. Stage B Page 6 Parts** | **Confirmed:** Selecting `Yes` for Federal Theft Law `PARTS LABELING` on the State portal **dynamically opens all 14 component part input boxes** (`Left Front Fender` → `Pickup Cargo Box`). Sequential conditional filler selects `Yes`, waits for the 14 boxes to open, and fills all 14 automatically. |

---

## 2. Form-Specific Findings Verified from Blank `TR-13A (Rev. 08/26)` & `TR-13B (4/17)`

Inspecting the actual blank forms surfaced **8 critical nuances** baked directly into our schemas and extraction logic:

1. **Combined Owner Name + DLN/PID Line (`TR-13A` Page 1, Part 1):**
   - `Owner's name and driver's license number or ID number` share **one single box** on `TR-13A`, and **every application includes a DLN or State ID—even when the owner is a Business**. Our parser splits `owner_name` from `applicant_dln_or_pid` for both Individual and Business owners (detecting Michigan's `[A-Z]\d{12}` format → `has_dln=True`, `dln_state="MI"`) so a DLN never bleeds into `Owner Name` and Business cases never mistakenly suppress the DLN.
2. **Owner Phone Number Across Old & New `TR-13A` Revisions (Confirmed):**
   - Older `TR-13A` revisions include a printed Owner Phone box, whereas `TR-13A (Rev. 08/26)` removed it—when missing from the form, Jeff grabs the phone number from the applicant's email. Our semantic VLM extractor pulls `owner_phone` automatically whenever an older revision has it, and the UI surfaces an unflagged **quick-paste Owner Phone input** at the top of Stage A Page 1 for email copy-paste.
3. **No Separate `Title Issuing State` Box on `TR-13A`:**
   - `TR-13A` Page 1 only asks for `Current title number:`. `title_state` is pulled from the attached **Vehicle Title PDF** when present (or state prefix written beside the title #), defaulting to `MI` with an amber confirm badge when inferred.
4. **3-Page `TR-13A` Dual-VIN Check & Dual-Mechanic Support (`Page 1` + `Page 2` + `Page 3`):**
   - Cross-checks the applicant-written VIN on **Page 1 (Part 1)** against the mechanic-written VIN on **Page 3 (Part 4)**.
   - Captures **both stacked Mechanic Certification rows** on Page 3 (`Mechanic printed name`, `Mechanic certificate number`, `Certificate expiration date`, `Repair facility number`).
   - Combines **Page 1 Part 2** (`Explain the repairs conducted`) + **Page 2 Part 3** (`Major component part` 10-row × 6-column table) on the left side of the lightweight Receipt eyeball comparison.
5. **INVERTED Public VIN Plate Checkbox on `TR-13B`:**
   - Paper `TR-13B` Row 4 reads: `PUBLIC VIN (IF PUBLIC VIN PLATE IS MISSING, [ ] CHECK HERE)` + `REASON GIVEN FOR MISSING VIN PLATE`.
   - Boolean mapping is explicitly inverted for Stage B Page 5: **Unchecked on paper → Portal `Has Public VIN Plate = Yes`**; **Checked on paper → Portal `Has Public VIN Plate = No`** (plus captures `missing_vin_plate_reason` if the portal reveals a conditional reason field).
6. **Confirmed 14-Part Federal Theft Law Expansion on `TR-13B` (Stage B Page 6):**
   - When `PARTS LABELING` is checked **`Yes`** on `TR-13B`, 14 component lines sit directly underneath (`Left/Right Front Fender`, `Left/Right Front Door`, `Left/Right Rear Door`, `Trunk Floor Pan`, `Left/Right Rear Quarter`, `Front/Rear Bumper`, `Hood`, `Deck Lid / Tailgate`, `Pickup Cargo Box`)—and **selecting `Yes` on Stage B Page 6 of the State portal opens all 14 input boxes**. All 14 lines are extracted, cross-checked against the vehicle's Public VIN / replacement part IDs, and filled sequentially once the conditional boxes expand.
7. **Implicit `MI` State Defaults on `TR-13B`:**
   - `DRIVERS LICENSE OR PID NUMBER OF APPLICANT` has no separate state box (auto-infers `MI` for `[A-Z]\d{12}` or parses written 2-letter state prefix).
   - `INSPECTION LOCATION - CITY & ZIP` has no printed state box (auto-defaults `Inspection State = "MI"`).
8. **Red Control Number & Pass/Fail Metadata on `TR-13B`:**
   - Top-right **Red Control Number** (e.g., `540888` at normalized region `x: 0.80–0.96, y: 0.04–0.10`) uses full-color 300 DPI crop + Pillow/NumPy red-channel enhancement (`R - max(G,B)`).
   - Also captures `VEHICLE PASSED` / `VEHICLE FAILED` checkboxes and `SVI NUMBER` from the `POLICE OFFICER CERTIFICATION` block in case any portal step references them.

---

## 3. Exact Field & Portal Page Specification

### Stage A — Pre-Inspection (`TR-13A` 3 Pages + `Receipts` or `Title`) → 4 Portal Pages

| Portal Page | Fields to Fill | Source / Form Nuance |
| :--- | :--- | :--- |
| **Page 1** | Owner Name, Phone Number, **Ownership Type (`Business` / `Individual`)** | `Owner Name` split cleanly from combined Name+DLN box on `TR-13A` P1; `Phone` via quick-paste or margin/invoice scan; `Business` vs `Individual` inferred with 1-click toggle |
| **Page 2** | Officer's Agency, Officer's Rank, Police Complaint Number | Officer Static Profile (with per-case inline override for Complaint #) |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | `TR-13A` P1 `Owner's address (street)`, `City`, `State`, `ZIP code` |
| **Page 4** | Vehicle VIN, Vehicle Title Number, Vehicle Title State, Mechanic Number, Applicant Has DLN (`Yes`/`No`), DLN/PID State, DLN / MI DLN field(s) | VIN cross-checked between `TR-13A` P1 & P3 + ISO 3779 check-digit; `Mechanic certificate number` from `TR-13A` P3 (supports 1–2 rows); DLN split from `TR-13A` P1 combined box |

---

### Stage B — Post-Inspection (Standalone 1-Page `TR-13B`) → 7 Portal Pages

| Portal Page | Fields to Fill | Source / Form Nuance |
| :--- | :--- | :--- |
| **Page 1** | **Control Number** (red number, top-right of `TR-13B`) | Full-color 300 DPI crop (`x: 0.80–0.96, y: 0.04–0.10`) + red-channel boost |
| **Page 2** | Inspection Duration (min), Record Inspection Date, Dealer Number *(if available)*, Physical Inspection Duration (min), Physical Inspection Date, Inspection Fee *(printed)*, LEIN/NCIC Check Date | `INSPECTION OF RECORDS DURATION`, `DATE OF INSPECTION OF RECORDS`, `DEALER LICENSE NUMBER`, `PHYSICAL INSPECTION DURATION`, `DATE OF PHYSICAL INSPECTION`, `INSPECTION FEE`, `DATE LEIN / NCIC CHECK COMPLETED` |
| **Page 3** | Street Address, City, Zip Code, State, *(optional: Unit Type, Unit Number, Address Line 2)* | `INSPECTION LOCATION - ADDRESS` & `CITY & ZIP` (State defaults to `MI`) |
| **Page 4** | Applicant First Name, Middle Name *(if available)*, Last Name, Has DLN (`Yes`/`No`), DLN State, DLN Number | `NAME OF PERSON PRESENTING VEHICLE FOR INSPECTION (APPLICANT)` split into First/Middle/Last; `DRIVERS LICENSE OR PID NUMBER OF APPLICANT` (infers `MI` for `[A-Z]\d{12}`) |
| **Page 5** | Has Public VIN Plate (`Yes`/`No`), Public VIN *(printed)*, *(optional: Missing VIN Plate Reason)*, Engine Number, Unibody/Secondary VIN *(if available)*, Frame/Secondary VIN, Transmission Number, VIN from Federal Certification Label | **Inverted checkbox:** `IF PUBLIC VIN PLATE IS MISSING, CHECK HERE` unchecked → `Yes`, checked → `No`; all 17-char VINs cross-checked against Public VIN + check digit |
| **Page 6** | Required Major Component Parts Labeling per Federal Theft Law (`Yes`/`No`), *(optional: 14 observed component label numbers if `Yes` expands on portal)*, Free-form Comments | `PARTS LABELING` Yes/No + 14 component lines (`Left Front Fender` ... `Pickup Cargo Box`) + `COMMENTS` box |
| **Page 7** | Officer's Badge Number *(+ optional Passed/Failed & SVI # if mapped)* | Officer Static Profile default (`OFFICER BADGE #`) |

---

## 4. Phased Execution Roadmap

1. **Phase 1 (`M1: v0.1`) — Core Schemas, Form Splitters & VIN/Date/Ownership Engines (`shared/` + `tests/unit/`)**
2. **Phase 2 (`M2: v0.2`) — Exact `TR-13A (08/26)` & `TR-13B (4/17)` Templates + Stateless RTX 4080 Worker (`forms/` + `inference-worker/`)**
3. **Phase 3 (`M3: v0.3`) — Local Hub Daemon, Wake-on-LAN & Ephemeral 24h Session Store (`local-hub/`)**
4. **Phase 4 (`M4: v0.4`) — Shared React UI & Native Windows WebView2 + System Tray App (`ui/` + `desktop-app/`)**
5. **Phase 5 (`M5: v1.0`) — Chrome/Edge MV3 Side Panel Extension, Mock Portal & GitHub Releases Portable `.exe` (`browser-extension/` + `.github/workflows/`)**

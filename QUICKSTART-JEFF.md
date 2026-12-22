# JeffAutomation — 1-Page Setup & Daily Guide (Dell OptiPlex)

100% in-house Michigan Salvage Inspection assistant (`TR-13A` Pre-Inspection + `TR-13B` Post-Inspection). **Zero cloud APIs, zero external data bleed, zero Python/Node/Git required on Jeff's PC.**

---

## One-Time Setup on Jeff's Dell OptiPlex (~5 Minutes)

### 1. Unzip & Pin the Desktop Companion App
1. Download `JeffAutomation-OptiPlex.zip` from GitHub Releases and unzip it to **`C:\JeffAutomation\`**.
2. Right-click **`C:\JeffAutomation\JeffAutomation.exe`** → **Pin to taskbar** (or Desktop shortcut).
3. Double-click **`JeffAutomation.exe`** to launch.
   - *Tip:* Clicking **`X`** on the window minimizes it quietly to the **Windows System Tray** (so the Chrome/Edge Side Panel stays connected). Only clicking **`End Shift & Quit`** wipes temporary files and closes it completely.

### 2. Load the Chrome or Microsoft Edge Side Panel Extension
1. Open **Chrome** (`chrome://extensions`) or **Edge** (`edge://extensions`).
2. Turn on **Developer mode** (top-right in Chrome, left sidebar in Edge).
3. Click **Load unpacked** and select **`C:\JeffAutomation\browser-extension`**.
4. Pin the **JeffAutomation** icon to your browser toolbar—clicking it opens the Side Panel beside the State of Michigan portal.

### 3. Enter Officer Static Profile & LAN 4080 Settings (Once)
1. Click **Officer Profile** in the top bar of JeffAutomation.
2. Fill in your 4 static defaults:
   - **Officer's Agency** & **Officer's Rank** *(Stage A, Page 2)*
   - **Default Police Complaint Number** *(Stage A, Page 2 — overridable per vehicle)*
   - **Officer Badge #** *(Stage B, Page 7)*
3. Paste the **4080 Worker LAN URL** (`http://<4080-LAN-IP>:47822`), **Shared Auth Token**, and **4080 MAC Address** (for Wake-on-LAN) printed by `scripts\setup-4080-worker.ps1` on the 4080 PC, then click **Save Settings**.

### 4. Map the State of Michigan Portal Once (~5 Minutes)
1. Log into the State of Michigan salvage portal normally and open the **JeffAutomation Side Panel**.
2. Click **Map Fields** in the Side Panel.
3. On each wizard page (**Stage A: Pages 1–4**, **Stage B: Pages 1–7**):
   - Select the matching page in the dropdown (e.g., `Stage A — Page 1`).
   - Click **Pick Page Anchor**, then click the page's unique heading on the portal.
   - Click **Pick** next to each field in the sidebar, then click the matching input box/dropdown/radio button on the portal.
   - *(On Stage B Page 6, click `Yes` on the portal first so all 14 Federal Theft Law part boxes appear, then pick each box once.)*
4. Click **Export JSON Backup** if you want a local backup copy.

---

## Nightly Workflow
1. **Start Shift:** Double-click `JeffAutomation.exe`.
2. **Drop PDFs:** Drag 1 vehicle's PDFs onto **`+ New Vehicle Case`** (or drop tonight's full pile onto **`Bulk Batch Drop`** and attach any unassigned receipts) in either the Desktop App or the Side Panel.
3. **Quick Review:** Glance at the cropped handwriting snippets, paste missing Owner Phone numbers on `TR-13A (Rev. 08/26)` from the email, click any VIN repair pill if flagged, and eyeball the 2-column **Receipts Check** tab.
4. **Fill State Portal:** Click **Fill Page** (or enable **Auto-fill on page load**)—JeffAutomation populates each wizard screen sequentially (including conditional DLN and 14 Theft Law boxes) and **never clicks Next or Submit**.
5. **End Shift:** Click **End Shift & Purge** (or right-click the System Tray icon → **End Shift & Quit**) to immediately wipe all temporary PDFs/crops from `%LOCALAPPDATA%\JeffAutomation\session\`. *(A 7-day automatic sweeper also cleans anything forgotten — configurable in Officer Profile.)*

---

## Updating JeffAutomation (1-Click over LAN)
Once the updater-enabled build (`v1.0.8`+) is installed in `C:\JeffAutomation\`, you no longer need to download or unzip updates manually:
1. Whenever a new version is published on the 4080 server, an **`Update vX.Y.Z`** button appears in the top bar (or right-click the System Tray icon → **Check for Updates**).
2. Click **`Update vX.Y.Z`** → **`Download & Install`**. The app downloads over the local network, verifies integrity, replaces the files safely, and restarts automatically (**all settings, portal mappings, and any open cases are preserved**).
3. If the Chrome/Edge Side Panel shows **`Extension Update Ready — Reload`**, click **Reload** (and click the toolbar icon if the panel closes).

---

## Fast Startup Tips (Dell OptiPlex)
- **Always install in `C:\JeffAutomation\`:** Never unzip `JeffAutomation-OptiPlex.zip` into `Downloads`, `Desktop`, `Documents`, or a `OneDrive`-synced folder.
- **Keep only one pinned shortcut:** Make sure your taskbar/Desktop shortcut points to `C:\JeffAutomation\JeffAutomation.exe` (with the `_internal\` folder right next to it), not an older pre-`v1.0.5` single-file `.exe`.
- **Optional one-time Windows Defender exclusion:** Because `JeffAutomation.exe` is unsigned and replaced during 1-click updates, Windows Defender can occasionally pause launch for 10–30+ seconds. To eliminate that pause, run PowerShell **as Administrator** once on the OptiPlex:
  ```powershell
  .\scripts\add-defender-exclusion.ps1 -InstallDir "C:\JeffAutomation"
  ```
- **Startup timing log (troubleshooting):** PII-free phase timings (including OS launch time) are recorded at `%LOCALAPPDATA%\JeffAutomation\logs\startup-timings.log`.

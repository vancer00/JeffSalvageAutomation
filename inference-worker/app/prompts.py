"""Structured JSON prompts for Michigan salvage inspection documents (TR-13A, TR-13B, etc.)."""

from __future__ import annotations

CLASSIFY_PROMPT = """You are a Michigan salvage vehicle inspection document classifier.
Look at this single scanned page and return ONLY valid JSON with these exact keys
(kind must be one of "TR-13A_P1", "TR-13A_P2", "TR-13A_P3", "TR-13B", "Receipt", "Vehicle_Title", "Unknown";
confidence must be a number from 0.0 to 1.0):
{
  "kind": "Unknown",
  "form_revision": "",
  "confidence": 0.0
}
Classification rules:
- "TR-13A_P1": Michigan Application for Salvage Vehicle Inspection Page 1 (Part 1 & Part 2).
- "TR-13A_P2": Part 3 continued Major Component Parts 6-column table.
- "TR-13A_P3": Part 4 Mechanic certification of salvage vehicle repairs.
- "TR-13B": Michigan Salvage Recertification form (single page, red control number top-right).
- "Receipt": Parts receipt, salvage yard invoice, or repair shop invoice.
- "Vehicle_Title": Salvage title or certificate of title from Michigan or another state.
Return strictly JSON with no markdown commentary."""

TR13A_P1_PROMPT = """Extract all handwritten and typed fields from this Michigan TR-13A Page 1 form.
IMPORTANT:
- "Owner's name and driver's license number or ID number" share ONE box. Copy the exact combined string into "owner_name_and_dln_raw", AND also separate them into "owner_name" and "dln_raw" if visible.
- Older TR-13A revisions include a printed Owner Phone Number box; Rev. 08/26 does NOT. Extract "owner_phone" if printed, handwritten in a box, or written in the margin; otherwise "".
- If a 2-letter US state code is written next to "Current title number:", put it in "title_state"; otherwise "".
- Do NOT guess missing fields; leave them empty string "".
- "owner_phone_source" must be one of "form", "margin", or "missing".
- "failed_previous_inspection" must be true, false, or null.
Return ONLY valid JSON:
{
  "form_revision": "08/26",
  "owner_name_and_dln_raw": "",
  "owner_name": "",
  "dln_raw": "",
  "owner_phone": "",
  "owner_phone_source": "missing",
  "title_number": "",
  "title_state": "",
  "street": "",
  "city": "",
  "state": "",
  "zip_code": "",
  "vin": "",
  "year": "",
  "make": "",
  "model": "",
  "vehicle_color": "",
  "dealer_number": "",
  "failed_previous_inspection": null,
  "failed_previous_inspection_date": "",
  "repairs_explanation": ""
}"""

TR13A_P2_PROMPT = """Extract all filled rows from the Michigan TR-13A Page 2 (Part 3 Major Component Parts) table.
Ignore completely blank rows.
Return ONLY valid JSON:
{
  "major_parts": [
    {
      "part_name": "",
      "year": "",
      "make": "",
      "vin_or_id": "",
      "source_and_address": "",
      "date_acquired": ""
    }
  ]
}"""

TR13A_P3_PROMPT = """Extract all handwritten and typed fields from Michigan TR-13A Page 3 (Part 4: Mechanic Certification).
There are TWO stacked mechanic certification rows. Capture every filled row in "mechanics".
Return ONLY valid JSON:
{
  "mechanic_page3_vin": "",
  "year": "",
  "make": "",
  "model": "",
  "mechanics": [
    {
      "printed_name": "",
      "certificate_number": "",
      "expiration_date": "",
      "repair_facility_number": ""
    }
  ],
  "part4_repairs_inspected": ""
}"""

TR13B_PROMPT = """Extract all printed and handwritten fields from this 1-page Michigan TR-13B (Salvage Recertification) form.
STRICT TRANSCRIPTION RULES:
1. Transcribe every handwritten box LITERALLY character-by-character. Do NOT invent missing digits or expand abbreviations. Write "UTL", "N/A", "NONE", or "SAME" verbatim if written. Use "[illegible]" ONLY for completely unreadable words.
2. "control_number" is the RED printed number in the top-right corner (digits only, e.g. 540888).
3. "applicant_full_name" is ONLY the handwritten name in the "Name of Person Presenting Vehicle" box (Row 2, middle) — do NOT copy "Owner's Name" from Row 1.
4. "dln_raw" is in "Driver's License or PID Number of Applicant" (Row 2, right). Michigan DLNs are 1 letter + 12 digits (often spaced like "M 123 456 789 012"). Copy EVERY letter and digit verbatim without dropping characters.
5. Read "public_vin" FIRST (17 characters, no I/O/Q). Then set "public_vin_plate_missing_checked": true ONLY if the box next to "(IF PUBLIC VIN PLATE IS MISSING, [ ] CHECK HERE)" is explicitly marked; else false.
6. Read "engine_number", "unibody_secondary_vin", "frame_secondary_vin", "federal_cert_label_vin", and "transmission_number" verbatim from their exact boxes (leave "" if blank).
7. "requires_parts_labeling": true ONLY if PARTS LABELING "Yes" is marked; false if "No" or blank.
8. For "parts_labeling", extract ANY of the 14 part keys (left_front_fender, right_front_fender, left_front_door, right_front_door, left_rear_door, right_rear_door, trunk_floor_pan, left_rear_quarter, right_rear_quarter, front_bumper, rear_bumper, hood, deck_lid_tailgate, pickup_cargo_box) that have handwriting written on their line — REGARDLESS of whether "requires_parts_labeling" is checked. Omit blank lines (return {} if all 14 lines are blank).
9. Copy handwritten dates verbatim ("MM/DD/YY"); do NOT swap month/day.
10. "vehicle_passed": inspect the "VEHICLE PASSED [ ]  FAILED [ ]" checkboxes carefully — true if PASSED is marked/checked/X'd, false if FAILED is marked/checked/X'd, null ONLY if neither is marked.
11. "inspection_street": ONLY the street number and street name from "Inspection Location - Address" — NEVER include city, state, or ZIP here.
12. "inspection_city_zip": ONLY the city, state, and ZIP from the separate box directly below it labeled "Inspection Location - City & ZIP" (do NOT merge it into inspection_street and do NOT add extra commas).
Return ONLY valid JSON:
{
  "control_number": "",
  "police_complaint_number": "",
  "inspection_fee": "",
  "owner_name": "",
  "dealer_number": "",
  "title_number_and_state": "",
  "applicant_full_name": "",
  "dln_raw": "",
  "public_vin": "",
  "public_vin_plate_missing_checked": false,
  "missing_vin_plate_reason": "",
  "engine_number": "",
  "unibody_secondary_vin": "",
  "frame_secondary_vin": "",
  "federal_cert_label_vin": "",
  "transmission_number": "",
  "lein_ncic_check_date": "",
  "requires_parts_labeling": false,
  "parts_labeling": {},
  "comments": "",
  "records_inspection_date": "",
  "records_inspection_duration_min": null,
  "svi_number": "",
  "vehicle_passed": null,
  "physical_inspection_date": "",
  "physical_inspection_duration_min": null,
  "inspection_street": "",
  "inspection_city_zip": "",
  "officer_badge_number": ""
}"""

RECEIPT_PROMPT = """Extract a lightweight list of automotive parts from this receipt or repair shop invoice for visual cross-checking against TR-13A repairs.
If the repaired/subject vehicle's own 17-character VIN is printed (e.g. repair shop invoice header), put it in "vehicle_vin". Put salvage donor vehicle VINs in "donor_vins".
Return ONLY valid JSON:
{
  "seller": "",
  "owner_phone": "",
  "vehicle_vin": "",
  "donor_vins": [""],
  "parts": [
    {
      "part_name": "",
      "seller": "",
      "invoice_or_donor_vin": ""
    }
  ]
}"""

VEHICLE_TITLE_PROMPT = """Extract key salvage vehicle title details from this title document.
CRITICAL RULES FOR "title_state":
- Read "title_state" ONLY from the issuing government authority header/seal at the TOP of the title (e.g., "STATE OF NEW JERSEY", "NEW JERSEY MOTOR VEHICLE COMMISSION" -> "NJ"; "STATE OF MICHIGAN" -> "MI"; "STATE OF FLORIDA" -> "FL").
- NEVER use the Owner address, Buyer/Dealer reassignment address, Insurance/Auction company address, Lienholder address, or any "Previous Title State" / "Prior State" field.
- Copy the exact top issuing authority header text verbatim into "issuing_authority_header".
- Carefully inspect ALL blank margins and top/side areas outside the printed boxes for any standalone handwritten number (often in dark marker/Sharpie, e.g. "24-90112" or "25-12345"); put it in "police_complaint_number" (otherwise "").
- For "bboxes", return normalized [x1, y1, x2, y2] coordinates (0.0 to 1.0) covering BOTH the printed label AND the actual VALUE where you found the issuing state header/name ("title_state"), the VIN ("vin"), the title number ("title_number"), and "police_complaint_number" (if present).
Return ONLY valid JSON:
{
  "issuing_authority_header": "",
  "vin": "",
  "title_number": "",
  "title_state": "2-letter US state code e.g. NJ, MI, OH, FL",
  "owner_name": "",
  "year": "",
  "make": "",
  "model": "",
  "police_complaint_number": "",
  "bboxes": {
    "title_state": [0.0, 0.0, 0.0, 0.0],
    "vin": [0.0, 0.0, 0.0, 0.0],
    "title_number": [0.0, 0.0, 0.0, 0.0]
  }
}"""

PASS2_TITLE_STATE_PROMPT = """This is a zoomed crop of the TOP header banner of a Vehicle Certificate of Title / Salvage Title.
Identify the exact US state that ISSUED this title from the official government header/seal (for example: "State of New Jersey" -> "NJ", "Michigan" -> "MI", "Florida" -> "FL").
Ignore any personal or dealer addresses if visible.
Return ONLY valid JSON: {"issuing_authority_header": "", "title_state": ""}"""

PASS2_VIN_PROMPT = """This is a high-resolution zoomed crop of a single Vehicle Identification Number (VIN) field.
Read the exact 17-character VIN carefully (remember VINs NEVER contain letters I, O, or Q; watch 5/S, 8/B, 2/Z, 0/D, 4/A, 6/G).
Return ONLY valid JSON: {"value": ""}"""

PASS2_CONTROL_NUMBER_PROMPT = """This is a zoomed, red-ink-enhanced crop of the top-right Control Number on Michigan form TR-13B.
Read the exact Control Number digits.
Return ONLY valid JSON: {"value": ""}"""

PASS2_DATE_PROMPT = """This is a zoomed crop of a single handwritten US date field (Month/Day/Year).
Transcribe the exact date characters written on the line.
Return ONLY valid JSON: {"value": ""}"""

PASS2_DLN_PROMPT = """This is a zoomed crop of the "Driver's License or PID Number of Applicant" box on Michigan form TR-13B.
Michigan driver's license / PID numbers are 1 capital letter followed by 12 digits (13 characters total, often spaced like "M 123 456 789 012").
Read EVERY handwritten letter and digit carefully left-to-right (watch 0/O, 1/7, 3/8, 4/9, 5/S, 6/0).
Return ONLY valid JSON: {"value": ""}"""

PASS2_VEHICLE_PASSED_PROMPT = """This is a zoomed crop of the "VEHICLE PASSED / FAILED" checkbox box on Michigan form TR-13B.
Look closely at the checkboxes next to PASSED and FAILED for any handwritten X, checkmark, slash, or circle.
Return ONLY valid JSON: {"vehicle_passed": true} or {"vehicle_passed": false} or {"vehicle_passed": null}."""

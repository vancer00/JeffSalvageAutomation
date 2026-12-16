"""Structured JSON prompts for Michigan salvage inspection documents (TR-13A, TR-13B, etc.)."""

from __future__ import annotations

CLASSIFY_PROMPT = """You are a Michigan salvage vehicle inspection document classifier.
Look at this single scanned page and return ONLY valid JSON with these exact keys:
{
  "kind": "TR-13A_P1" | "TR-13A_P2" | "TR-13A_P3" | "TR-13B" | "Receipt" | "Vehicle_Title" | "Unknown",
  "form_revision": "string (e.g. '08/26', 'old', '4/17', or '')",
  "confidence": 0.0 to 1.0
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
- If this is an OLDER TR-13A revision (not Rev. 08/26), include normalized [x1, y1, x2, y2] (0.0 to 1.0) "bboxes" for key fields ("owner_name_and_dln", "title_number", "owner_street", "owner_city", "owner_state", "owner_zip", "vin", "year", "make", "model", "dealer_number"). IMPORTANT: each bbox MUST cover BOTH the printed field label AND the handwritten/typed VALUE sitting below it (not just the label text).
- Do NOT guess missing fields; leave them empty string "".
Return ONLY valid JSON:
{
  "form_revision": "08/26 or old",
  "owner_name_and_dln_raw": "",
  "owner_name": "",
  "dln_raw": "",
  "owner_phone": "",
  "owner_phone_source": "form" | "margin" | "missing",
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
  "failed_previous_inspection": true | false | null,
  "failed_previous_inspection_date": "",
  "repairs_explanation": "",
  "bboxes": {}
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
CRITICAL DETAILS:
1. "control_number" is the RED number printed in the top-right corner (e.g. 540888).
2. "public_vin_plate_missing_checked": true ONLY if the box next to "(IF PUBLIC VIN PLATE IS MISSING, [ ] CHECK HERE)" is explicitly checked/marked; false if empty/unchecked.
3. "requires_parts_labeling": true if PARTS LABELING "Yes" is checked, false if "No" is checked or blank.
4. When PARTS LABELING is checked Yes, extract all 14 component lines under "Record Number" using the exact keys below.
5. Copy handwritten dates verbatim (e.g. "12/10/26"); do NOT swap month/day.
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
  "public_vin_plate_missing_checked": false,
  "missing_vin_plate_reason": "",
  "public_vin": "",
  "engine_number": "",
  "unibody_secondary_vin": "",
  "frame_secondary_vin": "",
  "federal_cert_label_vin": "",
  "transmission_number": "",
  "lein_ncic_check_date": "",
  "requires_parts_labeling": false,
  "parts_labeling": {
    "left_front_fender": "",
    "right_front_fender": "",
    "left_front_door": "",
    "right_front_door": "",
    "left_rear_door": "",
    "right_rear_door": "",
    "trunk_floor_pan": "",
    "left_rear_quarter": "",
    "right_rear_quarter": "",
    "front_bumper": "",
    "rear_bumper": "",
    "hood": "",
    "deck_lid_tailgate": "",
    "pickup_cargo_box": ""
  },
  "comments": "",
  "records_inspection_date": "",
  "records_inspection_duration_min": null,
  "svi_number": "",
  "vehicle_passed": true | false | null,
  "physical_inspection_date": "",
  "physical_inspection_duration_min": null,
  "inspection_street": "",
  "inspection_city_zip": "",
  "officer_badge_number": ""
}"""

RECEIPT_PROMPT = """Extract a lightweight list of automotive parts from this receipt or repair shop invoice for visual cross-checking against TR-13A repairs.
Return ONLY valid JSON:
{
  "seller": "",
  "owner_phone": "",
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
- Also check if a Police Complaint Number is handwritten (often in Sharpie/marker) anywhere in the margins or blank areas of the title; if so put it in "police_complaint_number" (otherwise "").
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

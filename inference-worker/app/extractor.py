"""Two-pass RAM-only document classifier & structured extractor for the 4080 worker."""

from __future__ import annotations

import io
import re
from typing import Any, Protocol

from PIL import Image

from shared.crops import (
    boost_red_ink,
    crop_normalized_region,
    image_to_png_bytes,
    load_form_template,
)
from shared.dates import parse_us_date
from shared.parsers import (
    US_STATE_CODES,
    classify_ownership,
    format_us_phone,
    normalize_us_state,
    parse_address,
    parse_dln_box,
    split_owner_and_dln,
    split_person_name,
)
from shared.schemas import DocumentKind
from shared.vin import validate_vin

from . import prompts

_VALID_KINDS: frozenset[str] = frozenset(
    {"TR-13A_P1", "TR-13A_P2", "TR-13A_P3", "TR-13B", "Receipt", "Vehicle_Title", "Unknown"}
)


class VisionClientProtocol(Protocol):
    """Protocol for OllamaVisionClient (enables 100% offline mocked tests)."""

    async def generate_json(self, prompt: str, images_png: list[bytes]) -> dict[str, Any]: ...


def _safe_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    if isinstance(val, int):
        return val
    digits = re.sub(r"\D", "", str(val))
    return int(digits) if digits else None


def _crop_from_template(
    image: Image.Image,
    template_name: str,
    page_index: int,
    field_name: str,
) -> tuple[bytes, bytes | None]:
    tpl = load_form_template(template_name)
    spec = tpl.get("pages", {}).get(str(page_index), {}).get(field_name)
    if not spec:
        return image_to_png_bytes(image), None
    bbox = tuple(float(v) for v in spec["bbox"])
    cropped = crop_normalized_region(image, bbox, pad=0.004)  # type: ignore[arg-type]
    raw_bytes = image_to_png_bytes(cropped)
    enhanced = image_to_png_bytes(boost_red_ink(cropped)) if spec.get("red_boost") else None
    return raw_bytes, enhanced


class PageExtractor:
    """Stateless two-pass extractor processing page images strictly in RAM."""

    def __init__(self, vision_client: VisionClientProtocol) -> None:
        self._vision = vision_client

    async def classify_page(self, image_bytes: bytes) -> dict[str, Any]:
        """Classify a single rendered PDF page buffer without writing anything to disk."""
        raw = await self._vision.generate_json(prompts.CLASSIFY_PROMPT, [image_bytes])
        kind = str(raw.get("kind", "Unknown"))
        if kind not in _VALID_KINDS:
            kind = "Unknown"
        confidence = float(raw.get("confidence", 0.0) or 0.0)
        return {
            "kind": kind,
            "form_revision": str(raw.get("form_revision", "") or ""),
            "confidence": max(0.0, min(1.0, confidence)),
        }

    async def extract_page(
        self,
        image_bytes: bytes,
        kind_hint: DocumentKind | None = None,
    ) -> dict[str, Any]:
        """Classify (if needed), extract structured fields, and run Pass-2 zoom re-reads."""
        cached_image: Image.Image | None = None

        def _get_image() -> Image.Image:
            nonlocal cached_image
            if cached_image is None:
                cached_image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            return cached_image

        if kind_hint and kind_hint != "Unknown":
            kind: DocumentKind = kind_hint
            classification = {"kind": kind, "form_revision": "", "confidence": 1.0}
        else:
            classification = await self.classify_page(image_bytes)
            kind = classification["kind"]

        pass2_fields: list[str] = []

        if kind == "TR-13A_P1":
            raw = await self._vision.generate_json(prompts.TR13A_P1_PROMPT, [image_bytes])
            fields = await self._postprocess_tr13a_p1(_get_image(), raw, pass2_fields)
        elif kind == "TR-13A_P2":
            raw = await self._vision.generate_json(prompts.TR13A_P2_PROMPT, [image_bytes])
            fields = {"major_parts": raw.get("major_parts") or []}
        elif kind == "TR-13A_P3":
            raw = await self._vision.generate_json(prompts.TR13A_P3_PROMPT, [image_bytes])
            fields = await self._postprocess_tr13a_p3(_get_image(), raw, pass2_fields)
        elif kind == "TR-13B":
            raw = await self._vision.generate_json(prompts.TR13B_PROMPT, [image_bytes])
            fields = await self._postprocess_tr13b(_get_image(), raw, pass2_fields)
        elif kind == "Receipt":
            raw = await self._vision.generate_json(prompts.RECEIPT_PROMPT, [image_bytes])
            fields = self._postprocess_receipt(raw)
        elif kind == "Vehicle_Title":
            raw = await self._vision.generate_json(prompts.VEHICLE_TITLE_PROMPT, [image_bytes])
            fields = await self._postprocess_title(_get_image(), raw, pass2_fields)
        else:
            fields = {}

        return {
            "kind": kind,
            "classification": classification,
            "fields": fields,
            "pass2_rereads": pass2_fields,
        }

    async def _reread_vin_crop(
        self,
        image: Image.Image,
        template_name: str,
        page_index: int,
        field_name: str,
        current_vin: str,
        expected_year: str = "",
        expected_make: str = "",
    ) -> tuple[str, bool]:
        """Re-read a zoomed VIN crop if ISO 3779 check-digit fails on Pass 1."""
        check1 = validate_vin(current_vin, expected_year=expected_year, expected_make=expected_make)
        if check1.check_digit_valid is True or not current_vin:
            return check1.normalized or current_vin, False

        crop_bytes, _ = _crop_from_template(image, template_name, page_index, field_name)
        reread = await self._vision.generate_json(prompts.PASS2_VIN_PROMPT, [crop_bytes])
        candidate = str(reread.get("value", "") or "").strip()
        if candidate:
            check2 = validate_vin(
                candidate, expected_year=expected_year, expected_make=expected_make
            )
            if check2.check_digit_valid is True or (
                check2.length == 17 and check1.length != 17
            ):
                return check2.normalized, True
        return check1.normalized, True

    async def _reread_date_crop(
        self,
        image: Image.Image,
        template_name: str,
        page_index: int,
        field_name: str,
        raw_date: str,
    ) -> tuple[str, bool]:
        """Re-read a zoomed date crop if Pass 1 failed US date parsing."""
        if not raw_date:
            return "", False
        parsed1 = parse_us_date(raw_date)
        if parsed1.valid:
            return parsed1.iso_date, False

        crop_bytes, _ = _crop_from_template(image, template_name, page_index, field_name)
        reread = await self._vision.generate_json(prompts.PASS2_DATE_PROMPT, [crop_bytes])
        candidate = str(reread.get("value", "") or "").strip()
        if candidate:
            parsed2 = parse_us_date(candidate)
            if parsed2.valid:
                return parsed2.iso_date, True
        return raw_date, True

    async def _postprocess_tr13a_p1(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        combined_raw = str(raw.get("owner_name_and_dln_raw", "") or "").strip()
        fallback_owner = str(raw.get("owner_name", "") or "").strip()
        fallback_dln = str(raw.get("dln_raw", "") or "").strip()

        if combined_raw:
            split = split_owner_and_dln(combined_raw)
            owner_name = split.owner_name or fallback_owner
            if not split.has_dln and fallback_dln:
                dln_parsed = parse_dln_box(fallback_dln)
                has_dln = dln_parsed.has_dln
                dln_state = dln_parsed.dln_state
                applicant_dln = dln_parsed.dln_number
            else:
                has_dln = split.has_dln
                dln_state = split.dln_state
                applicant_dln = split.dln_number
        else:
            split = split_owner_and_dln(f"{fallback_owner} {fallback_dln}".strip())
            owner_name = split.owner_name or fallback_owner
            has_dln = split.has_dln
            dln_state = split.dln_state
            applicant_dln = split.dln_number

        ownership = classify_ownership(owner_name)
        name_parts = (
            split_person_name(owner_name) if ownership.ownership_type == "Individual" else None
        )
        addr = parse_address(
            street_raw=str(raw.get("street", "") or ""),
            city_raw=str(raw.get("city", "") or ""),
            state_raw=str(raw.get("state", "") or ""),
            zip_raw=str(raw.get("zip_code", "") or ""),
            default_state="MI",
        )

        year = str(raw.get("year", "") or "").strip()
        make = str(raw.get("make", "") or "").strip()
        vin, did_p2 = await self._reread_vin_crop(
            image, "tr13a_0826", 0, "vin", str(raw.get("vin", "") or ""), year, make
        )
        if did_p2:
            pass2_fields.append("vin")

        phone_raw = str(raw.get("owner_phone", "") or "").strip()
        phone_fmt = format_us_phone(phone_raw) if phone_raw else ""
        phone_src = str(raw.get("owner_phone_source", "") or "")
        if phone_src not in {"form", "margin", "manual", "missing"}:
            phone_src = "form" if phone_fmt else "missing"

        title_number = str(raw.get("title_number", "") or "").strip()
        title_state_raw = str(raw.get("title_state", "") or "").strip().upper()
        if not title_state_raw and title_number:
            m_st = re.match(r"^([A-Z]{2})[\s\-:#]+([A-Z0-9-]+)$", title_number.upper())
            if m_st and m_st.group(1) in US_STATE_CODES:
                title_state_raw = m_st.group(1)

        return {
            "form_revision": str(raw.get("form_revision", "08/26") or "08/26"),
            "owner_name": owner_name,
            "owner_first_name": name_parts.first_name if name_parts else "",
            "owner_middle_name": name_parts.middle_name if name_parts else "",
            "owner_last_name": name_parts.last_name if name_parts else "",
            "owner_phone": phone_fmt,
            "owner_phone_source": phone_src,
            "ownership_type": ownership.ownership_type,
            "ownership_confidence": ownership.confidence,
            "owner_address": addr.model_dump(),
            "vin": vin,
            "year": year,
            "make": make,
            "model": str(raw.get("model", "") or "").strip(),
            "vehicle_color": str(raw.get("vehicle_color", "") or "").strip(),
            "dealer_number": str(raw.get("dealer_number", "") or "").strip(),
            "title_number": title_number,
            "title_state": title_state_raw or "MI",
            "title_state_inferred": not bool(title_state_raw),
            "has_dln": has_dln,
            "dln_state": dln_state or "MI",
            "applicant_dln": applicant_dln,
            "mi_dln": applicant_dln if (dln_state or "MI") == "MI" else "",
            "failed_previous_inspection": raw.get("failed_previous_inspection"),
            "failed_previous_inspection_date": str(
                raw.get("failed_previous_inspection_date", "") or ""
            ).strip(),
            "tr13a_repairs_explanation": str(raw.get("repairs_explanation", "") or "").strip(),
            "bboxes": raw.get("bboxes") if isinstance(raw.get("bboxes"), dict) else {},
        }

    async def _postprocess_tr13a_p3(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        p3_vin, did_p2 = await self._reread_vin_crop(
            image,
            "tr13a_0826",
            2,
            "mechanic_page3_vin",
            str(raw.get("mechanic_page3_vin", "") or ""),
            str(raw.get("year", "") or ""),
            str(raw.get("make", "") or ""),
        )
        if did_p2:
            pass2_fields.append("mechanic_page3_vin")

        mechanics = []
        for m in raw.get("mechanics") or []:
            if not isinstance(m, dict):
                continue
            if any(str(m.get(k, "") or "").strip() for k in ("printed_name", "certificate_number")):
                exp_raw = str(m.get("expiration_date", "") or "").strip()
                exp_parsed = parse_us_date(exp_raw) if exp_raw else None
                mechanics.append(
                    {
                        "printed_name": str(m.get("printed_name", "") or "").strip(),
                        "certificate_number": str(m.get("certificate_number", "") or "").strip(),
                        "expiration_date": (
                            exp_parsed.iso_date if exp_parsed and exp_parsed.valid else exp_raw
                        ),
                        "repair_facility_number": str(
                            m.get("repair_facility_number", "") or ""
                        ).strip(),
                    }
                )
        return {
            "mechanic_page3_vin": p3_vin,
            "mechanics": mechanics,
            "tr13a_part4_repairs_inspected": str(
                raw.get("part4_repairs_inspected", "") or ""
            ).strip(),
        }

    async def _postprocess_tr13b(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        # Pass-2 red-ink enhanced Control Number verification if empty or non-numeric
        ctrl = re.sub(r"\s+", "", str(raw.get("control_number", "") or ""))
        if not ctrl or not re.fullmatch(r"\d{4,10}", ctrl):
            raw_crop, enhanced_crop = _crop_from_template(image, "tr13b_0417", 0, "control_number")
            ctrl_images = [enhanced_crop, raw_crop] if enhanced_crop else [raw_crop]
            reread = await self._vision.generate_json(
                prompts.PASS2_CONTROL_NUMBER_PROMPT, ctrl_images
            )
            cand = re.sub(r"\s+", "", str(reread.get("value", "") or ""))
            if cand:
                ctrl = cand
            pass2_fields.append("control_number")

        # VIN Pass-2 checks
        pub_vin, p2_pub = await self._reread_vin_crop(
            image, "tr13b_0417", 0, "public_vin", str(raw.get("public_vin", "") or "")
        )
        if p2_pub:
            pass2_fields.append("public_vin")

        fed_vin, p2_fed = await self._reread_vin_crop(
            image,
            "tr13b_0417",
            0,
            "federal_cert_label_vin",
            str(raw.get("federal_cert_label_vin", "") or ""),
        )
        if p2_fed:
            pass2_fields.append("federal_cert_label_vin")

        # Dates with Pass-2 fallback
        rec_date, p2_rd = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "records_inspection_date",
            str(raw.get("records_inspection_date", "") or ""),
        )
        if p2_rd:
            pass2_fields.append("records_inspection_date")

        phys_date, p2_pd = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "physical_inspection_date",
            str(raw.get("physical_inspection_date", "") or ""),
        )
        if p2_pd:
            pass2_fields.append("physical_inspection_date")

        lein_date, p2_ld = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "lein_ncic_check_date",
            str(raw.get("lein_ncic_check_date", "") or ""),
        )
        if p2_ld:
            pass2_fields.append("lein_ncic_check_date")

        # Name, DLN, Address
        full_name = str(raw.get("applicant_full_name", "") or "").strip()
        name_parts = split_person_name(full_name)
        dln_parsed = parse_dln_box(str(raw.get("dln_raw", "") or ""), default_state="MI")
        insp_addr = parse_address(
            street_raw=str(raw.get("inspection_street", "") or ""),
            city_zip_combined=str(raw.get("inspection_city_zip", "") or ""),
            default_state="MI",
        )

        # Inverted Public VIN plate checkbox
        missing_checked = bool(raw.get("public_vin_plate_missing_checked", False))

        raw_parts = raw.get("parts_labeling")
        parts_items = (
            [
                {
                    "key": k,
                    "label": k.replace("_", " ").title(),
                    "observed_number": str(v or "").strip(),
                }
                for k, v in raw_parts.items()
            ]
            if isinstance(raw_parts, dict)
            else []
        )

        return {
            "control_number": ctrl,
            "police_complaint_number": str(raw.get("police_complaint_number", "") or "").strip(),
            "inspection_fee": str(raw.get("inspection_fee", "") or "").strip(),
            "owner_name": str(raw.get("owner_name", "") or "").strip(),
            "dealer_number": str(raw.get("dealer_number", "") or "").strip(),
            "title_number_and_state": str(raw.get("title_number_and_state", "") or "").strip(),
            "applicant_full_name": full_name,
            "applicant_first_name": name_parts.first_name,
            "applicant_middle_name": name_parts.middle_name,
            "applicant_last_name": name_parts.last_name,
            "has_dln": dln_parsed.has_dln,
            "dln_state": dln_parsed.dln_state or "MI",
            "dln_number": dln_parsed.dln_number,
            "public_vin_plate_missing_checked": missing_checked,
            "has_public_vin_plate": not missing_checked,
            "missing_vin_plate_reason": str(raw.get("missing_vin_plate_reason", "") or "").strip(),
            "public_vin": pub_vin,
            "engine_number": str(raw.get("engine_number", "") or "").strip(),
            "unibody_secondary_vin": str(raw.get("unibody_secondary_vin", "") or "").strip(),
            "frame_secondary_vin": str(raw.get("frame_secondary_vin", "") or "").strip(),
            "transmission_number": str(raw.get("transmission_number", "") or "").strip(),
            "federal_cert_label_vin": fed_vin,
            "lein_ncic_check_date": lein_date,
            "requires_parts_labeling": bool(raw.get("requires_parts_labeling", False)),
            "parts_labeling_items": parts_items,
            "comments": str(raw.get("comments", "") or "").strip(),
            "records_inspection_date": rec_date,
            "records_inspection_duration_min": _safe_int(
                raw.get("records_inspection_duration_min")
            ),
            "physical_inspection_date": phys_date,
            "physical_inspection_duration_min": _safe_int(
                raw.get("physical_inspection_duration_min")
            ),
            "inspection_address": insp_addr.model_dump(),
            "officer_badge_number": str(raw.get("officer_badge_number", "") or "").strip(),
            "vehicle_passed": raw.get("vehicle_passed"),
            "svi_number": str(raw.get("svi_number", "") or "").strip(),
        }

    def _postprocess_receipt(self, raw: dict[str, Any]) -> dict[str, Any]:
        seller = str(raw.get("seller", "") or "").strip()
        parts = []
        for item in raw.get("parts") or []:
            if not isinstance(item, dict):
                continue
            part_name = str(item.get("part_name", "") or "").strip()
            if part_name:
                parts.append(
                    {
                        "part_name": part_name,
                        "seller": str(item.get("seller", "") or seller).strip(),
                        "invoice_or_donor_vin": str(
                            item.get("invoice_or_donor_vin", "") or ""
                        ).strip(),
                    }
                )
        donor_vins = [
            validate_vin(str(v)).normalized
            for v in (raw.get("donor_vins") or [])
            if str(v or "").strip()
        ]
        phone_raw = str(raw.get("owner_phone", "") or "").strip()
        return {
            "seller": seller,
            "owner_phone": format_us_phone(phone_raw) if phone_raw else "",
            "donor_vins": [v for v in donor_vins if v],
            "parts": parts,
        }

    async def _postprocess_title(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        vin = validate_vin(str(raw.get("vin", "") or "")).normalized
        header_raw = str(raw.get("issuing_authority_header", "") or "").strip()
        header_state = normalize_us_state(header_raw)
        raw_state = normalize_us_state(str(raw.get("title_state", "") or ""))
        bboxes = dict(raw.get("bboxes")) if isinstance(raw.get("bboxes"), dict) else {}

        # Prefer the explicit top government header over any lower-page address state (#38)
        resolved_state = header_state or raw_state

        # If header & title_state disagree, or header wasn't captured, run Pass-2 on top banner
        if (header_state and raw_state and header_state != raw_state) or not header_state:
            banner_crop = crop_normalized_region(image, (0.0, 0.0, 1.0, 0.28))
            p2 = await self._vision.generate_json(
                prompts.PASS2_TITLE_STATE_PROMPT, [image_to_png_bytes(banner_crop)]
            )
            p2_header = str(p2.get("issuing_authority_header", "") or "").strip()
            p2_state = normalize_us_state(p2_header) or normalize_us_state(
                str(p2.get("title_state", "") or "")
            )
            if p2_state:
                resolved_state = p2_state
                if p2_header:
                    header_raw = p2_header
                pass2_fields.append("title_state")
                bboxes["title_state"] = [0.05, 0.02, 0.95, 0.24]

        return {
            "issuing_authority_header": header_raw,
            "vin": vin,
            "title_number": str(raw.get("title_number", "") or "").strip(),
            "title_state": resolved_state or "MI",
            "title_state_inferred": not bool(resolved_state),
            "owner_name": str(raw.get("owner_name", "") or "").strip(),
            "year": str(raw.get("year", "") or "").strip(),
            "make": str(raw.get("make", "") or "").strip(),
            "model": str(raw.get("model", "") or "").strip(),
            "police_complaint_number": str(raw.get("police_complaint_number", "") or "").strip(),
            "bboxes": bboxes,
        }

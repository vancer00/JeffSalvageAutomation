"""Two-pass RAM-only document classifier & structured extractor for the 4080 worker."""

from __future__ import annotations

import io
import math
import re
from typing import Any, Protocol

from PIL import Image

from shared.crops import (
    crop_normalized_region,
    deskew_image,
    encode_jpeg_bytes,
    extract_template_crops,
    image_to_png_bytes,
)
from shared.dates import parse_us_date
from shared.parsers import (
    US_STATE_CODES,
    classify_ownership,
    format_us_phone,
    normalize_us_state,
    parse_address,
    parse_dln_box,
    split_concatenated_location,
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

    async def generate_json(
        self,
        prompt: str,
        images_png: list[bytes],
        *,
        model: str | None = None,
    ) -> dict[str, Any]: ...


_TRUE_STRINGS: frozenset[str] = frozenset(
    {"true", "yes", "y", "1", "checked", "x", "on", "pass", "passed"}
)
_FALSE_STRINGS: frozenset[str] = frozenset(
    {"false", "no", "n", "0", "unchecked", "off", "fail", "failed"}
)
_NULL_STRINGS: frozenset[str] = frozenset({"", "null", "none", "n/a", "na", "unknown"})


def _as_str(val: Any) -> str:
    """Convert VLM scalar values safely to trimmed strings without turning None into 'None'."""
    if val is None or isinstance(val, (bool, list, dict)):
        return ""
    return str(val).strip()


def _parse_bool(val: Any, default: bool = False) -> bool:
    """Coerce VLM boolean responses safely (so 'false'/'no'/'0' never evaluate True)."""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val) if math.isfinite(float(val)) else default
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in _TRUE_STRINGS:
            return True
        if norm in _FALSE_STRINGS or norm in _NULL_STRINGS:
            return False
    return default


def _parse_optional_bool(val: Any) -> bool | None:
    """Coerce tri-state VLM booleans (true/false/null) without inverting strings."""
    if val is None or isinstance(val, (list, dict)):
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        if not math.isfinite(float(val)):
            return None
        return bool(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in _NULL_STRINGS:
            return None
        if norm in _TRUE_STRINGS:
            return True
        if norm in _FALSE_STRINGS:
            return False
    return None


def _safe_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool) or val == "":
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        return int(round(val)) if math.isfinite(val) else None
    match = re.search(r"-?\d+(?:\.\d+)?", str(val).strip())
    if not match:
        return None
    try:
        num = float(match.group(0))
        return int(round(num)) if math.isfinite(num) else None
    except ValueError:
        return None


def _normalize_part_key(raw_key: Any) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", _as_str(raw_key).lower()).strip("_")
    if cleaned.startswith("part_"):
        cleaned = cleaned[5:]
    return cleaned


def _crop_from_template(
    image: Image.Image,
    template_name: str,
    page_index: int,
    field_name: str,
) -> tuple[bytes, bytes | None]:
    crops = extract_template_crops(
        image,
        template_name,
        page_index=page_index,
        fields=[field_name],
        auto_register=True,
    )
    res = crops.get(field_name)
    if res is None:
        return image_to_png_bytes(image), None
    return res.png_bytes, res.enhanced_png_bytes


class PageExtractor:
    """Stateless two-pass extractor processing page images strictly in RAM."""

    def __init__(
        self,
        vision_client: VisionClientProtocol,
        *,
        tr13b_model: str | None = None,
    ) -> None:
        self._vision = vision_client
        self._tr13b_model = (tr13b_model or "").strip() or None

    async def _generate(
        self,
        prompt: str,
        images_png: list[bytes],
        *,
        model: str | None = None,
    ) -> dict[str, Any]:
        if model is None:
            return await self._vision.generate_json(prompt, images_png)
        return await self._vision.generate_json(prompt, images_png, model=model)

    async def classify_page(self, image_bytes: bytes) -> dict[str, Any]:
        """Classify a single rendered PDF page buffer without writing anything to disk."""
        raw = await self._vision.generate_json(prompts.CLASSIFY_PROMPT, [image_bytes])
        kind = _as_str(raw.get("kind")) or "Unknown"
        if kind not in _VALID_KINDS:
            kind = "Unknown"
        raw_conf = raw.get("confidence", 0.0)
        try:
            confidence = (
                float(raw_conf)
                if raw_conf not in (None, "") and not isinstance(raw_conf, bool)
                else 0.0
            )
            if not math.isfinite(confidence):
                confidence = 0.0
        except (TypeError, ValueError):
            confidence = 0.0
        return {
            "kind": kind,
            "form_revision": _as_str(raw.get("form_revision")),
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
            fields = self._postprocess_tr13a_p2(raw)
        elif kind == "TR-13A_P3":
            raw = await self._vision.generate_json(prompts.TR13A_P3_PROMPT, [image_bytes])
            fields = await self._postprocess_tr13a_p3(_get_image(), raw, pass2_fields)
        elif kind == "TR-13B":
            deskewed = deskew_image(_get_image())
            cached_image = deskewed
            tr13b_bytes = encode_jpeg_bytes(deskewed, max_dim=1600, quality=88)
            raw = await self._generate(
                prompts.TR13B_PROMPT, [tr13b_bytes], model=self._tr13b_model
            )
            fields = await self._postprocess_tr13b(deskewed, raw, pass2_fields)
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
        *,
        model: str | None = None,
        reread_if_empty: bool = False,
    ) -> tuple[str, bool]:
        """Re-read a zoomed VIN crop if ISO 3779 check-digit fails (or empty when enabled)."""
        cleaned = (current_vin or "").strip()
        if cleaned.upper() in {"UTL", "N/A", "NA", "NONE"}:
            return cleaned.upper(), False
        check1 = validate_vin(cleaned, expected_year=expected_year, expected_make=expected_make)
        if check1.check_digit_valid is True or (not cleaned and not reread_if_empty):
            return check1.normalized or cleaned, False

        crop_bytes, _ = _crop_from_template(image, template_name, page_index, field_name)
        reread = await self._generate(prompts.PASS2_VIN_PROMPT, [crop_bytes], model=model)
        candidate = str(reread.get("value", "") or "").strip()
        if candidate:
            if candidate.upper() in {"UTL", "N/A", "NA", "NONE"} and not cleaned:
                return candidate.upper(), True
            check2 = validate_vin(
                candidate, expected_year=expected_year, expected_make=expected_make
            )
            if check2.check_digit_valid is True or (
                check2.length == 17 and check1.length != 17
            ) or not cleaned:
                return check2.normalized or candidate, True
        return check1.normalized or cleaned, True

    async def _reread_date_crop(
        self,
        image: Image.Image,
        template_name: str,
        page_index: int,
        field_name: str,
        raw_date: str,
        *,
        model: str | None = None,
        reread_if_empty: bool = False,
    ) -> tuple[str, bool]:
        """Re-read a zoomed date crop if Pass 1 failed US date parsing (or empty when enabled)."""
        cleaned = (raw_date or "").strip()
        if not cleaned and not reread_if_empty:
            return "", False
        if cleaned:
            parsed1 = parse_us_date(cleaned)
            if parsed1.valid:
                return parsed1.iso_date, False

        crop_bytes, _ = _crop_from_template(image, template_name, page_index, field_name)
        reread = await self._generate(prompts.PASS2_DATE_PROMPT, [crop_bytes], model=model)
        candidate = str(reread.get("value", "") or "").strip()
        if candidate:
            parsed2 = parse_us_date(candidate)
            if parsed2.valid:
                return parsed2.iso_date, True
            if not cleaned:
                return candidate, True
        return cleaned, True

    def _postprocess_tr13a_p2(self, raw: dict[str, Any]) -> dict[str, Any]:
        raw_parts = raw.get("major_parts")
        rows: list[dict[str, str]] = []
        if isinstance(raw_parts, list):
            for row in raw_parts:
                if not isinstance(row, dict):
                    continue
                cleaned_row = {
                    "part_name": _as_str(row.get("part_name")),
                    "year": _as_str(row.get("year")),
                    "make": _as_str(row.get("make")),
                    "vin_or_id": _as_str(row.get("vin_or_id")),
                    "source_and_address": _as_str(row.get("source_and_address")),
                    "date_acquired": _as_str(row.get("date_acquired")),
                }
                if any(cleaned_row.values()):
                    rows.append(cleaned_row)
        return {"major_parts": rows}

    async def _postprocess_tr13a_p1(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        combined_raw = _as_str(raw.get("owner_name_and_dln_raw"))
        fallback_owner = _as_str(raw.get("owner_name"))
        fallback_dln = _as_str(raw.get("dln_raw"))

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
            split = (
                split_owner_and_dln(fallback_owner)
                if fallback_owner
                else split_owner_and_dln("")
            )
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

        ownership = classify_ownership(owner_name)
        name_parts = (
            split_person_name(owner_name) if ownership.ownership_type == "Individual" else None
        )
        addr = parse_address(
            street_raw=_as_str(raw.get("street")),
            city_raw=_as_str(raw.get("city")),
            state_raw=_as_str(raw.get("state")),
            zip_raw=_as_str(raw.get("zip_code")),
            default_state="MI",
        )

        year = _as_str(raw.get("year"))
        make = _as_str(raw.get("make"))
        vin, did_p2 = await self._reread_vin_crop(
            image, "tr13a_0826", 0, "vin", _as_str(raw.get("vin")), year, make
        )
        if did_p2:
            pass2_fields.append("vin")

        phone_raw = _as_str(raw.get("owner_phone"))
        phone_fmt = format_us_phone(phone_raw) if phone_raw else ""
        phone_src = _as_str(raw.get("owner_phone_source"))
        if phone_src not in {"form", "margin", "manual", "missing"}:
            phone_src = "form" if phone_fmt else "missing"

        title_number = _as_str(raw.get("title_number"))
        title_state_raw = normalize_us_state(_as_str(raw.get("title_state")))
        if not title_state_raw and title_number:
            m_st = re.match(r"^([A-Z]{2})[\s\-:#]+([A-Z0-9-]+)$", title_number.upper())
            if m_st and m_st.group(1) in US_STATE_CODES:
                title_state_raw = m_st.group(1)

        return {
            "form_revision": _as_str(raw.get("form_revision")) or "08/26",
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
            "model": _as_str(raw.get("model")),
            "vehicle_color": _as_str(raw.get("vehicle_color")),
            "dealer_number": _as_str(raw.get("dealer_number")),
            "title_number": title_number,
            "title_state": title_state_raw or "MI",
            "title_state_inferred": not bool(title_state_raw),
            "has_dln": has_dln,
            "dln_state": dln_state or "MI",
            "applicant_dln": applicant_dln,
            "mi_dln": applicant_dln if (has_dln and (dln_state or "MI") == "MI") else "",
            "failed_previous_inspection": _parse_optional_bool(
                raw.get("failed_previous_inspection")
            ),
            "failed_previous_inspection_date": _as_str(raw.get("failed_previous_inspection_date")),
            "tr13a_repairs_explanation": _as_str(raw.get("repairs_explanation")),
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
            _as_str(raw.get("mechanic_page3_vin")),
            _as_str(raw.get("year")),
            _as_str(raw.get("make")),
        )
        if did_p2:
            pass2_fields.append("mechanic_page3_vin")

        raw_mechs = raw.get("mechanics")
        mechanics = []
        if isinstance(raw_mechs, list):
            for m in raw_mechs:
                if not isinstance(m, dict):
                    continue
                p_name = _as_str(m.get("printed_name"))
                c_num = _as_str(m.get("certificate_number"))
                if p_name or c_num:
                    exp_raw = _as_str(m.get("expiration_date"))
                    exp_parsed = parse_us_date(exp_raw) if exp_raw else None
                    mechanics.append(
                        {
                            "printed_name": p_name,
                            "certificate_number": c_num,
                            "expiration_date": (
                                exp_parsed.iso_date if exp_parsed and exp_parsed.valid else exp_raw
                            ),
                            "repair_facility_number": _as_str(m.get("repair_facility_number")),
                        }
                    )
        return {
            "mechanic_page3_vin": p3_vin,
            "mechanics": mechanics,
            "tr13a_part4_repairs_inspected": _as_str(raw.get("part4_repairs_inspected")),
        }

    async def _postprocess_tr13b(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        t13b_model = self._tr13b_model

        # Inverted Public VIN plate checkbox (coerce string booleans safely!)
        missing_checked = _parse_bool(raw.get("public_vin_plate_missing_checked"), default=False)

        # Pass-2 red-ink enhanced Control Number verification (sequential single-image calls
        # to avoid ollama#17321 identical-dimension multi-image frame-merge bug).
        ctrl = re.sub(r"\s+", "", _as_str(raw.get("control_number")))
        if not ctrl or not re.fullmatch(r"\d{4,10}", ctrl):
            raw_crop, enhanced_crop = _crop_from_template(image, "tr13b_0417", 0, "control_number")
            candidates = [b for b in (enhanced_crop, raw_crop) if b]
            for crop_bytes in candidates:
                reread = await self._generate(
                    prompts.PASS2_CONTROL_NUMBER_PROMPT,
                    [crop_bytes],
                    model=t13b_model,
                )
                cand_raw = _as_str(reread.get("value")) if isinstance(reread, dict) else ""
                cand_digits = re.sub(r"\D", "", cand_raw)
                if re.fullmatch(r"\d{4,10}", cand_digits):
                    ctrl = cand_digits
                    break
                if cand_digits and not re.search(r"\d", ctrl):
                    ctrl = cand_digits
            pass2_fields.append("control_number")

        # VIN Pass-2 checks (empty public_vin triggers Pass-2 only when plate is not missing)
        pub_vin, p2_pub = await self._reread_vin_crop(
            image,
            "tr13b_0417",
            0,
            "public_vin",
            _as_str(raw.get("public_vin")),
            model=t13b_model,
            reread_if_empty=not missing_checked,
        )
        if p2_pub:
            pass2_fields.append("public_vin")

        fed_vin, p2_fed = await self._reread_vin_crop(
            image,
            "tr13b_0417",
            0,
            "federal_cert_label_vin",
            _as_str(raw.get("federal_cert_label_vin")),
            model=t13b_model,
        )
        if p2_fed:
            pass2_fields.append("federal_cert_label_vin")

        # Dates with Pass-2 fallback (including empty dates on TR-13B)
        rec_date, p2_rd = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "records_inspection_date",
            _as_str(raw.get("records_inspection_date")),
            model=t13b_model,
            reread_if_empty=True,
        )
        if p2_rd:
            pass2_fields.append("records_inspection_date")

        phys_date, p2_pd = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "physical_inspection_date",
            _as_str(raw.get("physical_inspection_date")),
            model=t13b_model,
            reread_if_empty=True,
        )
        if p2_pd:
            pass2_fields.append("physical_inspection_date")

        lein_date, p2_ld = await self._reread_date_crop(
            image,
            "tr13b_0417",
            0,
            "lein_ncic_check_date",
            _as_str(raw.get("lein_ncic_check_date")),
            model=t13b_model,
            reread_if_empty=True,
        )
        if p2_ld:
            pass2_fields.append("lein_ncic_check_date")

        # DLN Pass-2 zoomed crop when Pass-1 DLN is missing or fails validation
        dln_raw_str = _as_str(raw.get("dln_raw"))
        dln_parsed = parse_dln_box(dln_raw_str, default_state="MI")
        if not dln_parsed.has_dln:
            dln_crop, _ = _crop_from_template(image, "tr13b_0417", 0, "dln_number")
            reread_dln = await self._generate(
                prompts.PASS2_DLN_PROMPT, [dln_crop], model=t13b_model
            )
            cand_dln = _as_str(reread_dln.get("value")) if isinstance(reread_dln, dict) else ""
            if cand_dln:
                cand_parsed = parse_dln_box(cand_dln, default_state="MI")
                if cand_parsed.has_dln or not dln_raw_str:
                    dln_parsed = cand_parsed
            pass2_fields.append("dln_number")

        # Vehicle Passed / Failed checkbox Pass-2 zoomed crop when Pass-1 returned None
        vehicle_passed = _parse_optional_bool(raw.get("vehicle_passed"))
        if vehicle_passed is None:
            vp_crop, _ = _crop_from_template(image, "tr13b_0417", 0, "vehicle_passed")
            reread_vp = await self._generate(
                prompts.PASS2_VEHICLE_PASSED_PROMPT, [vp_crop], model=t13b_model
            )
            cand_vp = (
                _parse_optional_bool(reread_vp.get("vehicle_passed"))
                if isinstance(reread_vp, dict)
                else None
            )
            if cand_vp is not None:
                vehicle_passed = cand_vp
            pass2_fields.append("vehicle_passed")

        # Name & 0ms deterministic location split (fixes concatenated street+city/ZIP)
        full_name = _as_str(raw.get("applicant_full_name"))
        name_parts = split_person_name(full_name)
        street_clean, city_zip_clean = split_concatenated_location(
            _as_str(raw.get("inspection_street")),
            _as_str(raw.get("inspection_city_zip")),
        )
        insp_addr = parse_address(
            street_raw=street_clean,
            city_zip_combined=city_zip_clean,
            default_state="MI",
        )

        raw_parts = raw.get("parts_labeling")
        parts_items = []
        if isinstance(raw_parts, dict):
            for k, v in raw_parts.items():
                norm_key = _normalize_part_key(k)
                if not norm_key:
                    continue
                parts_items.append(
                    {
                        "key": norm_key,
                        "label": norm_key.replace("_", " ").title(),
                        "observed_number": _as_str(v),
                    }
                )

        return {
            "control_number": ctrl,
            "police_complaint_number": _as_str(raw.get("police_complaint_number")),
            "inspection_fee": _as_str(raw.get("inspection_fee")),
            "owner_name": _as_str(raw.get("owner_name")),
            "dealer_number": _as_str(raw.get("dealer_number")),
            "title_number_and_state": _as_str(raw.get("title_number_and_state")),
            "applicant_full_name": full_name,
            "applicant_first_name": name_parts.first_name,
            "applicant_middle_name": name_parts.middle_name,
            "applicant_last_name": name_parts.last_name,
            "has_dln": dln_parsed.has_dln,
            "dln_state": dln_parsed.dln_state or "MI",
            "dln_number": dln_parsed.dln_number,
            "public_vin_plate_missing_checked": missing_checked,
            "has_public_vin_plate": not missing_checked,
            "missing_vin_plate_reason": _as_str(raw.get("missing_vin_plate_reason")),
            "public_vin": pub_vin,
            "engine_number": _as_str(raw.get("engine_number")),
            "unibody_secondary_vin": _as_str(raw.get("unibody_secondary_vin")),
            "frame_secondary_vin": _as_str(raw.get("frame_secondary_vin")),
            "transmission_number": _as_str(raw.get("transmission_number")),
            "federal_cert_label_vin": fed_vin,
            "lein_ncic_check_date": lein_date,
            "requires_parts_labeling": _parse_bool(
                raw.get("requires_parts_labeling"), default=False
            ),
            "parts_labeling_items": parts_items,
            "comments": _as_str(raw.get("comments")),
            "records_inspection_date": rec_date,
            "records_inspection_duration_min": _safe_int(
                raw.get("records_inspection_duration_min")
            ),
            "physical_inspection_date": phys_date,
            "physical_inspection_duration_min": _safe_int(
                raw.get("physical_inspection_duration_min")
            ),
            "inspection_address": insp_addr.model_dump(),
            "officer_badge_number": _as_str(raw.get("officer_badge_number")),
            "vehicle_passed": vehicle_passed,
            "svi_number": _as_str(raw.get("svi_number")),
        }

    def _postprocess_receipt(self, raw: dict[str, Any]) -> dict[str, Any]:
        seller = _as_str(raw.get("seller"))
        raw_parts = raw.get("parts")
        parts = []
        if isinstance(raw_parts, list):
            for item in raw_parts:
                if not isinstance(item, dict):
                    continue
                part_name = _as_str(item.get("part_name"))
                if part_name:
                    parts.append(
                        {
                            "part_name": part_name,
                            "seller": _as_str(item.get("seller")) or seller,
                            "invoice_or_donor_vin": _as_str(item.get("invoice_or_donor_vin")),
                        }
                    )
        raw_vins = raw.get("donor_vins")
        donor_vins = (
            [
                validate_vin(_as_str(v)).normalized
                for v in raw_vins
                if _as_str(v)
            ]
            if isinstance(raw_vins, list)
            else []
        )
        vehicle_vin_raw = _as_str(raw.get("vehicle_vin"))
        vehicle_vin = validate_vin(vehicle_vin_raw).normalized if vehicle_vin_raw else ""
        phone_raw = _as_str(raw.get("owner_phone"))
        return {
            "seller": seller,
            "owner_phone": format_us_phone(phone_raw) if phone_raw else "",
            "vehicle_vin": vehicle_vin,
            "donor_vins": [v for v in donor_vins if v],
            "parts": parts,
        }

    async def _postprocess_title(
        self,
        image: Image.Image,
        raw: dict[str, Any],
        pass2_fields: list[str],
    ) -> dict[str, Any]:
        vin = validate_vin(_as_str(raw.get("vin"))).normalized
        header_raw = _as_str(raw.get("issuing_authority_header"))
        header_state = normalize_us_state(header_raw)
        raw_state = normalize_us_state(_as_str(raw.get("title_state")))
        bboxes = dict(raw.get("bboxes")) if isinstance(raw.get("bboxes"), dict) else {}

        # Prefer the explicit top government header over any lower-page address state (#38)
        resolved_state = header_state or raw_state

        # If header & title_state disagree, or header wasn't captured, run Pass-2 on top banner
        if (header_state and raw_state and header_state != raw_state) or not header_state:
            banner_crop = crop_normalized_region(image, (0.0, 0.0, 1.0, 0.28))
            p2 = await self._vision.generate_json(
                prompts.PASS2_TITLE_STATE_PROMPT, [image_to_png_bytes(banner_crop)]
            )
            p2_header = _as_str(p2.get("issuing_authority_header")) if isinstance(p2, dict) else ""
            p2_state = normalize_us_state(p2_header) or (
                normalize_us_state(_as_str(p2.get("title_state"))) if isinstance(p2, dict) else ""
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
            "title_number": _as_str(raw.get("title_number")),
            "title_state": resolved_state or "MI",
            "title_state_inferred": not bool(resolved_state),
            "owner_name": _as_str(raw.get("owner_name")),
            "year": _as_str(raw.get("year")),
            "make": _as_str(raw.get("make")),
            "model": _as_str(raw.get("model")),
            "police_complaint_number": _as_str(raw.get("police_complaint_number")),
            "bboxes": bboxes,
        }

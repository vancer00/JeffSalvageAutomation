"""Canonical Pydantic v2 schemas for JeffAutomation (Issue #1).

Verified against blank Michigan forms TR-13A (Rev. 08/26, 3 pages) and TR-13B (4/17, 1 page),
plus Jeff's confirmed portal behaviors.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from shared.dates import DEFAULT_PORTAL_DATE_FORMAT, DateFormat, format_portal_date
from shared.parsers import OwnershipType, format_us_phone, split_person_name

DocumentKind = Literal[
    "TR-13A_P1",
    "TR-13A_P2",
    "TR-13A_P3",
    "TR-13B",
    "Receipt",
    "Vehicle_Title",
    "Unknown",
]
CaseStage = Literal["stage_a", "stage_b"]
CaseStatus = Literal[
    "pending",
    "extracting",
    "needs_review",
    "ready",
    "submitted",
    "manual_fallback",
]
GpuStatus = Literal["ready", "waking", "busy", "offline", "manual"]
FlagSeverity = Literal["info", "warning", "error"]

# Exact 14 Federal Motor Vehicle Theft Law component lines on TR-13B (4/17)
FEDERAL_THEFT_PARTS: tuple[tuple[str, str], ...] = (
    ("left_front_fender", "Left Front Fender"),
    ("right_front_fender", "Right Front Fender"),
    ("left_front_door", "Left Front Door"),
    ("right_front_door", "Right Front Door"),
    ("left_rear_door", "Left Rear Door"),
    ("right_rear_door", "Right Rear Door"),
    ("trunk_floor_pan", "Trunk Floor Pan"),
    ("left_rear_quarter", "Left Rear Quarter"),
    ("right_rear_quarter", "Right Rear Quarter"),
    ("front_bumper", "Front Bumper"),
    ("rear_bumper", "Rear Bumper"),
    ("hood", "Hood"),
    ("deck_lid_tailgate", "Deck Lid / Tailgate"),
    ("pickup_cargo_box", "Pickup Cargo Box"),
)


class OfficerProfile(BaseModel):
    """Static officer defaults persisted locally across shifts (non-PII config)."""

    agency: str = ""
    rank: str = ""
    badge_number: str = ""
    svi_number: str = ""
    telephone_number: str = ""


class AddressData(BaseModel):
    """Structured portal address (Stage A Page 3 and Stage B Page 3)."""

    street: str = ""
    city: str = ""
    state: str = "MI"
    zip_code: str = ""
    unit_type: str = ""
    unit_number: str = ""
    address_line_2: str = ""
    state_inferred: bool = False

    @model_validator(mode="after")
    def _normalize_state(self) -> AddressData:
        self.state = (self.state or "").strip().upper() or "MI"
        return self


class MechanicCertification(BaseModel):
    """One mechanic row from TR-13A Page 3 (Part 4 supports up to 2 stacked rows)."""

    printed_name: str = ""
    certificate_number: str = ""
    expiration_date: str = ""
    repair_facility_number: str = ""


class MajorComponentPartRow(BaseModel):
    """One row from TR-13A Page 2 (Part 3 8-row x 6-column Major Component Parts table)."""

    part_name: str = ""
    year: str = ""
    make: str = ""
    vin_or_id: str = ""
    source_and_address: str = ""
    date_acquired: str = ""


class ReceiptPartItem(BaseModel):
    """Lightweight part item extracted from an attached Receipt PDF for eyeball matching."""

    part_name: str = ""
    seller: str = ""
    invoice_or_donor_vin: str = ""
    source_document_id: str = ""
    source_page_index: int = 0


class PartsLabelingItem(BaseModel):
    """One of the 14 Federal Theft Law component label lines on TR-13B Page 6."""

    key: str
    label: str
    observed_number: str = ""


def default_parts_labeling_items() -> list[PartsLabelingItem]:
    """Return all 14 canonical TR-13B parts labeling entries in form order."""
    return [PartsLabelingItem(key=k, label=lbl) for k, lbl in FEDERAL_THEFT_PARTS]


class ValidationFlag(BaseModel):
    """Actionable review flag attached to a field on a case."""

    field: str
    severity: FlagSeverity = "warning"
    message: str
    suggestions: list[str] = Field(default_factory=list)
    resolved: bool = False


class FieldCropMeta(BaseModel):
    """Normalized crop metadata and local image URLs for inline handwriting review."""

    field: str
    document_id: str
    page_index: int = 0
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    crop_url: str = ""
    enhanced_crop_url: str = ""


class StageAData(BaseModel):
    """Pre-Inspection data (TR-13A + Receipts or Vehicle Title) mapped to Portal Pages 1-4."""

    # Portal Page 1
    owner_name: str = ""
    owner_first_name: str = ""
    owner_middle_name: str = ""
    owner_last_name: str = ""
    owner_phone: str = ""
    owner_phone_source: Literal["form", "margin", "manual", "missing"] = "missing"
    ownership_type: OwnershipType = "Individual"
    ownership_confidence: float = 0.0
    form_revision: str = "08/26"

    # Portal Page 2 (Agency & Rank come from OfficerProfile; Complaint # is per-case only)
    police_complaint_number: str = ""

    # Portal Page 3
    owner_address: AddressData = Field(
        default_factory=lambda: AddressData(state="MI", state_inferred=True)
    )

    # Portal Page 4
    vin: str = ""
    mechanic_page3_vin: str = ""
    vin_cross_check_match: bool | None = None
    year: str = ""
    make: str = ""
    model: str = ""
    vehicle_color: str = ""
    dealer_number: str = ""
    failed_previous_inspection: bool | None = None
    failed_previous_inspection_date: str = ""
    title_number: str = ""
    title_state: str = "MI"
    title_state_inferred: bool = True
    mechanics: list[MechanicCertification] = Field(default_factory=list)
    selected_mechanic_index: int = 0
    mechanic_number: str = ""
    # Confirmed by Jeff: everyone gives a DLN or State ID, even for Business ownership
    has_dln: bool = True
    dln_state: str = "MI"
    applicant_dln: str = ""
    mi_dln: str = ""

    # Lightweight 2-column TR-13A vs. Receipts reconciliation
    tr13a_repairs_explanation: str = ""
    tr13a_part4_repairs_inspected: str = ""
    tr13a_major_parts: list[MajorComponentPartRow] = Field(default_factory=list)
    receipt_parts: list[ReceiptPartItem] = Field(default_factory=list)
    verified_part_keys: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _sync_derived_fields(self) -> StageAData:
        self.title_state = (self.title_state or "").strip().upper() or "MI"
        self.dln_state = (self.dln_state or "").strip().upper() or "MI"
        fields_set = self.model_fields_set
        if self.owner_phone:
            self.owner_phone = format_us_phone(self.owner_phone)
        if self.ownership_type == "Individual":
            if (
                self.owner_name
                and not (self.owner_first_name or self.owner_last_name)
                and "owner_first_name" not in fields_set
                and "owner_last_name" not in fields_set
            ):
                parts = split_person_name(self.owner_name)
                self.owner_first_name = parts.first_name
                self.owner_middle_name = parts.middle_name
                self.owner_last_name = parts.last_name
            elif (
                (self.owner_first_name or self.owner_last_name)
                and not self.owner_name
                and "owner_name" not in fields_set
            ):
                name_bits = (
                    self.owner_first_name,
                    self.owner_middle_name,
                    self.owner_last_name,
                )
                self.owner_name = " ".join(p for p in name_bits if p).strip()
        if self.mechanics:
            idx = max(0, min(self.selected_mechanic_index, len(self.mechanics) - 1))
            self.selected_mechanic_index = idx
            if (
                not self.mechanic_number
                and "mechanic_number" not in fields_set
                and self.mechanics[idx].certificate_number
            ):
                self.mechanic_number = self.mechanics[idx].certificate_number
        # Single source of truth: applicant_dln drives mi_dln
        if not self.applicant_dln and self.mi_dln and "applicant_dln" not in fields_set:
            self.applicant_dln = self.mi_dln
        self.mi_dln = self.applicant_dln if (self.has_dln and self.dln_state == "MI") else ""
        if self.vin and self.mechanic_page3_vin and self.vin_cross_check_match is None:
            self.vin_cross_check_match = self.vin.strip().upper() == (
                self.mechanic_page3_vin.strip().upper()
            )
        return self

    def to_portal_pages(self, profile: OfficerProfile) -> dict[str, dict[str, Any]]:
        """Project Stage A data onto the 4 State of Michigan portal wizard pages."""
        is_ind = self.ownership_type == "Individual"
        return {
            "A1": {
                "ownership_type": self.ownership_type,
                "owner_name": self.owner_name,
                "owner_first_name": self.owner_first_name if is_ind else "",
                "owner_middle_name": self.owner_middle_name if is_ind else "",
                "owner_last_name": self.owner_last_name if is_ind else "",
                "owner_phone": self.owner_phone,
            },
            "A2": {
                "officer_agency": profile.agency,
                "officer_rank": profile.rank,
                "police_complaint_number": self.police_complaint_number,
            },
            "A3": {
                "street": self.owner_address.street,
                "city": self.owner_address.city,
                "state": self.owner_address.state,
                "zip_code": self.owner_address.zip_code,
                "unit_type": self.owner_address.unit_type,
                "unit_number": self.owner_address.unit_number,
                "address_line_2": self.owner_address.address_line_2,
            },
            "A4": {
                "vin": self.vin,
                "title_number": self.title_number,
                "title_state": self.title_state,
                "mechanic_number": self.mechanic_number,
                "has_dln": self.has_dln,
                "dln_state": self.dln_state if self.has_dln else "",
                "applicant_dln": self.applicant_dln if self.has_dln else "",
                "mi_dln": self.applicant_dln if (self.has_dln and self.dln_state == "MI") else "",
            },
        }


class StageBData(BaseModel):
    """Post-Inspection data (standalone 1-page TR-13B) mapped to Portal Pages 1-7."""

    # Portal Page 1
    control_number: str = ""

    # Portal Page 2 (dates stored canonically as ISO YYYY-MM-DD)
    records_inspection_duration_min: int | None = None
    records_inspection_date: str = ""
    dealer_number: str = ""
    physical_inspection_duration_min: int | None = None
    physical_inspection_date: str = ""
    inspection_fee: str = ""
    lein_ncic_check_date: str = ""

    # Portal Page 3 (TR-13B only prints CITY & ZIP, so state defaults to MI)
    inspection_address: AddressData = Field(
        default_factory=lambda: AddressData(state="MI", state_inferred=True)
    )

    # Portal Page 4
    applicant_full_name: str = ""
    applicant_first_name: str = ""
    applicant_middle_name: str = ""
    applicant_last_name: str = ""
    has_dln: bool = True
    dln_state: str = "MI"
    dln_number: str = ""

    # Portal Page 5 — INVERTED paper checkbox:
    # Paper unchecked (False) => Portal Has Public VIN Plate = Yes (True)
    # Paper checked   (True)  => Portal Has Public VIN Plate = No  (False)
    public_vin_plate_missing_checked: bool = False
    has_public_vin_plate: bool = True
    missing_vin_plate_reason: str = ""
    public_vin: str = ""
    engine_number: str = ""
    unibody_secondary_vin: str = ""
    frame_secondary_vin: str = ""
    transmission_number: str = ""
    federal_cert_label_vin: str = ""

    # Portal Page 6 — Confirmed: selecting Yes opens all 14 part input boxes on portal
    requires_parts_labeling: bool = False
    parts_labeling_items: list[PartsLabelingItem] = Field(
        default_factory=default_parts_labeling_items
    )
    comments: str = ""

    # Portal Page 7 + printed TR-13B context
    officer_badge_number: str = ""
    vehicle_passed: bool | None = None
    svi_number: str = ""
    police_complaint_number: str = ""
    owner_name: str = ""
    title_number_and_state: str = ""

    @model_validator(mode="after")
    def _enforce_invariants(self) -> StageBData:
        self.dln_state = (self.dln_state or "").strip().upper() or "MI"
        fields_set = self.model_fields_set
        missing_set = "public_vin_plate_missing_checked" in fields_set
        has_set = "has_public_vin_plate" in fields_set

        if missing_set and not has_set:
            self.has_public_vin_plate = not self.public_vin_plate_missing_checked
        elif has_set and not missing_set:
            self.public_vin_plate_missing_checked = not self.has_public_vin_plate
        elif missing_set and has_set:
            if self.has_public_vin_plate == self.public_vin_plate_missing_checked:
                raise ValueError(
                    "Contradictory Public VIN plate flags: "
                    "has_public_vin_plate must equal (not public_vin_plate_missing_checked)"
                )

        if (
            self.applicant_full_name
            and not (self.applicant_first_name or self.applicant_last_name)
            and "applicant_first_name" not in fields_set
            and "applicant_last_name" not in fields_set
        ):
            parts = split_person_name(self.applicant_full_name)
            self.applicant_first_name = parts.first_name
            self.applicant_middle_name = parts.middle_name
            self.applicant_last_name = parts.last_name

        # Guarantee all 14 canonical parts labeling rows exist in exact form order
        existing_by_key: dict[str, str] = {}
        for item in self.parts_labeling_items:
            norm_k = item.key.strip().lower().replace(" ", "_")
            if norm_k.startswith("part_"):
                norm_k = norm_k[5:]
            existing_by_key[norm_k] = item.observed_number
        self.parts_labeling_items = [
            PartsLabelingItem(key=k, label=lbl, observed_number=existing_by_key.get(k, ""))
            for k, lbl in FEDERAL_THEFT_PARTS
        ]
        return self

    def to_portal_pages(
        self,
        profile: OfficerProfile,
        date_formats: dict[str, DateFormat] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Project Stage B data onto the 7 State of Michigan portal wizard pages."""
        fmts = date_formats or {}

        def _fmt_date(field_name: str, iso_val: str) -> str:
            if not iso_val:
                return ""
            target_fmt = fmts.get(field_name, DEFAULT_PORTAL_DATE_FORMAT)
            try:
                return format_portal_date(iso_val, target_fmt)
            except ValueError:
                return iso_val

        page6: dict[str, Any] = {
            "requires_parts_labeling": self.requires_parts_labeling,
            "comments": self.comments,
        }
        for item in self.parts_labeling_items:
            page6[f"part_{item.key}"] = item.observed_number if self.requires_parts_labeling else ""

        return {
            "B1": {
                "control_number": self.control_number,
            },
            "B2": {
                "records_inspection_duration_min": (
                    str(self.records_inspection_duration_min)
                    if self.records_inspection_duration_min is not None
                    else ""
                ),
                "records_inspection_date": _fmt_date(
                    "records_inspection_date", self.records_inspection_date
                ),
                "dealer_number": self.dealer_number,
                "physical_inspection_duration_min": (
                    str(self.physical_inspection_duration_min)
                    if self.physical_inspection_duration_min is not None
                    else ""
                ),
                "physical_inspection_date": _fmt_date(
                    "physical_inspection_date", self.physical_inspection_date
                ),
                "inspection_fee": self.inspection_fee,
                "lein_ncic_check_date": _fmt_date(
                    "lein_ncic_check_date", self.lein_ncic_check_date
                ),
            },
            "B3": {
                "street": self.inspection_address.street,
                "city": self.inspection_address.city,
                "state": self.inspection_address.state,
                "zip_code": self.inspection_address.zip_code,
                "unit_type": self.inspection_address.unit_type,
                "unit_number": self.inspection_address.unit_number,
                "address_line_2": self.inspection_address.address_line_2,
            },
            "B4": {
                "applicant_first_name": self.applicant_first_name,
                "applicant_middle_name": self.applicant_middle_name,
                "applicant_last_name": self.applicant_last_name,
                "has_dln": self.has_dln,
                "dln_state": self.dln_state if self.has_dln else "",
                "dln_number": self.dln_number if self.has_dln else "",
            },
            "B5": {
                "has_public_vin_plate": self.has_public_vin_plate,
                "missing_vin_plate_reason": (
                    "" if self.has_public_vin_plate else self.missing_vin_plate_reason
                ),
                "public_vin": self.public_vin,
                "engine_number": self.engine_number,
                "unibody_secondary_vin": self.unibody_secondary_vin,
                "frame_secondary_vin": self.frame_secondary_vin,
                "transmission_number": self.transmission_number,
                "federal_cert_label_vin": self.federal_cert_label_vin,
            },
            "B6": page6,
            "B7": {
                "officer_badge_number": self.officer_badge_number or profile.badge_number,
                "svi_number": self.svi_number or profile.svi_number,
                "vehicle_passed": self.vehicle_passed,
            },
        }


class DocumentArtifact(BaseModel):
    """Metadata for a single PDF stored inside the ephemeral nightly session folder."""

    document_id: str
    filename: str
    kind: DocumentKind = "Unknown"
    page_count: int = 1
    page_image_urls: list[str] = Field(default_factory=list)
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UnassignedReceipt(BaseModel):
    """Receipt PDF awaiting quick drag-to-assign onto a Stage A vehicle case."""

    receipt_id: str
    document: DocumentArtifact
    extracted_parts: list[ReceiptPartItem] = Field(default_factory=list)
    detected_donor_vins: list[str] = Field(default_factory=list)
    seller_hint: str = ""


class InspectionCase(BaseModel):
    """Nightly ephemeral case record synced across Desktop App and Browser Side Panel."""

    case_id: str
    stage: CaseStage
    status: CaseStatus = "pending"
    display_label: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    documents: list[DocumentArtifact] = Field(default_factory=list)
    stage_a: StageAData | None = None
    stage_b: StageBData | None = None
    pending_receipt_parts: list[ReceiptPartItem] = Field(default_factory=list)
    crops: dict[str, FieldCropMeta] = Field(default_factory=dict)
    flags: list[ValidationFlag] = Field(default_factory=list)
    manual_fallback: bool = False

    def build_portal_payload(
        self,
        profile: OfficerProfile,
        date_formats: dict[str, DateFormat] | None = None,
        stage: CaseStage | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Build page-keyed portal fill payload (A1-A4, B1-B7, or merged A+B)."""
        if stage == "stage_a":
            return self.stage_a.to_portal_pages(profile) if self.stage_a is not None else {}
        if stage == "stage_b":
            return (
                self.stage_b.to_portal_pages(profile, date_formats=date_formats)
                if self.stage_b is not None
                else {}
            )
        pages: dict[str, dict[str, Any]] = {}
        if self.stage_a is not None:
            pages.update(self.stage_a.to_portal_pages(profile))
        if self.stage_b is not None:
            pages.update(self.stage_b.to_portal_pages(profile, date_formats=date_formats))
        return pages

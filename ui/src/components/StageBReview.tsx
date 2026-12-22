import React, { useEffect, useState } from "react";
import type {
  DateFormat,
  FieldCropMeta,
  HubConfig,
  InspectionCase,
  OfficerProfile,
  StageBData
} from "../types";
import { CopyButton, FieldWithCrop } from "./FieldWithCrop";

interface StageBReviewProps {
  caseData: InspectionCase;
  profile: OfficerProfile;
  hubConfig: HubConfig;
  activePortalPage?: string;
  onPatchStageB: (patch: Record<string, unknown>) => void;
  onFocusCrop?: (crop: FieldCropMeta, label: string) => void;
}

type StageBTab = "B1" | "B2" | "B3" | "B4" | "B5" | "B6" | "B7";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function formatDatePreview(iso: string, fmt: DateFormat): { label: string; portal: string } | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso.trim());
  if (!m) return null;
  const [, y, mm, dd] = m;
  const monthIdx = Number(mm) - 1;
  const label = `${MONTHS[monthIdx] ?? mm} ${Number(dd)}, ${y}`;
  let portal = `${dd}-${mm}-${y}`;
  if (fmt === "MM/DD/YYYY") portal = `${mm}/${dd}/${y}`;
  else if (fmt === "MM-DD-YYYY") portal = `${mm}-${dd}-${y}`;
  else if (fmt === "YYYY-MM-DD") portal = `${y}-${mm}-${dd}`;
  return { label, portal };
}

export const StageBReview: React.FC<StageBReviewProps> = ({
  caseData,
  profile,
  hubConfig,
  activePortalPage,
  onPatchStageB,
  onFocusCrop
}) => {
  const b: StageBData = caseData.stage_b!;
  const [tab, setTab] = useState<StageBTab>("B1");
  const cropFor = (field: string): FieldCropMeta | undefined =>
    caseData.crops[`stage_b:${field}`] ?? caseData.crops[field];

  useEffect(() => {
    if (activePortalPage && ["B1", "B2", "B3", "B4", "B5", "B6", "B7"].includes(activePortalPage)) {
      setTab(activePortalPage as StageBTab);
    }
  }, [activePortalPage]);

  const flagsFor = (field: string) => caseData.flags.filter((f) => f.field === field);

  const renderDateField = (
    field: "records_inspection_date" | "physical_inspection_date" | "lein_ncic_check_date",
    label: string
  ) => {
    const val = b[field];
    const fmt: DateFormat = hubConfig.date_formats[field] ?? "DD-MM-YYYY";
    const preview = formatDatePreview(val, fmt);
    return (
      <FieldWithCrop
        label={label}
        crop={cropFor(field)}
        flags={flagsFor(field)}
        onFocusCrop={onFocusCrop}
        copyValue={preview?.portal || val}
        badge={
          preview ? (
            <span className="date-confirm">
              {preview.label} → {preview.portal}
            </span>
          ) : undefined
        }
      >
        <input
          placeholder="YYYY-MM-DD"
          value={val}
          onChange={(e) => onPatchStageB({ [field]: e.target.value })}
        />
      </FieldWithCrop>
    );
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="tabs">
        {(
          [
            ["B1", "P1: Ctrl #"],
            ["B2", "P2: Dates/Fee"],
            ["B3", "P3: Address"],
            ["B4", "P4: Applicant"],
            ["B5", "P5: VINs"],
            ["B6", "P6: Parts/Notes"],
            ["B7", "P7: Badge"]
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={`tab-btn ${tab === id ? "active" : ""}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {tab === "B1" && (
        <FieldWithCrop
          label="Red Control Number (Top-Right of TR-13B)"
          crop={cropFor("control_number")}
          flags={flagsFor("control_number")}
          onFocusCrop={onFocusCrop}
          copyValue={b.control_number}
        >
          <input
            className="mono"
            style={{ fontSize: 16, fontWeight: 700, color: "var(--danger)" }}
            value={b.control_number}
            onChange={(e) => onPatchStageB({ control_number: e.target.value.trim() })}
          />
        </FieldWithCrop>
      )}

      {tab === "B2" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="row-2">
            <FieldWithCrop
              label="Record Inspection Duration (min)"
              crop={cropFor("records_inspection_duration_min")}
              onFocusCrop={onFocusCrop}
              copyValue={
                b.records_inspection_duration_min !== null
                  ? String(b.records_inspection_duration_min)
                  : ""
              }
            >
              <input
                type="number"
                step={1}
                min={0}
                value={b.records_inspection_duration_min ?? ""}
                onChange={(e) => {
                  const raw = e.target.value.trim();
                  if (!raw) {
                    onPatchStageB({ records_inspection_duration_min: null });
                    return;
                  }
                  const n = Number(raw);
                  if (Number.isInteger(n) && n >= 0) {
                    onPatchStageB({ records_inspection_duration_min: n });
                  }
                }}
              />
            </FieldWithCrop>
            {renderDateField("records_inspection_date", "Record Inspection Date")}
          </div>

          <div className="row-2">
            <FieldWithCrop
              label="Physical Inspection Duration (min)"
              crop={cropFor("physical_inspection_duration_min")}
              onFocusCrop={onFocusCrop}
              copyValue={
                b.physical_inspection_duration_min !== null
                  ? String(b.physical_inspection_duration_min)
                  : ""
              }
            >
              <input
                type="number"
                step={1}
                min={0}
                value={b.physical_inspection_duration_min ?? ""}
                onChange={(e) => {
                  const raw = e.target.value.trim();
                  if (!raw) {
                    onPatchStageB({ physical_inspection_duration_min: null });
                    return;
                  }
                  const n = Number(raw);
                  if (Number.isInteger(n) && n >= 0) {
                    onPatchStageB({ physical_inspection_duration_min: n });
                  }
                }}
              />
            </FieldWithCrop>
            {renderDateField("physical_inspection_date", "Physical Inspection Date")}
          </div>

          <div className="row-2">
            <FieldWithCrop
              label="Dealer Number (Optional)"
              crop={cropFor("dealer_number")}
              onFocusCrop={onFocusCrop}
              copyValue={b.dealer_number}
            >
              <input
                value={b.dealer_number}
                onChange={(e) => onPatchStageB({ dealer_number: e.target.value })}
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Inspection Fee"
              crop={cropFor("inspection_fee")}
              onFocusCrop={onFocusCrop}
              copyValue={b.inspection_fee}
            >
              <input
                value={b.inspection_fee}
                onChange={(e) => onPatchStageB({ inspection_fee: e.target.value })}
              />
            </FieldWithCrop>
          </div>

          {renderDateField("lein_ncic_check_date", "LEIN / NCIC Check Date")}
        </div>
      )}

      {tab === "B3" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Inspection Street Address"
            crop={cropFor("inspection_street")}
            onFocusCrop={onFocusCrop}
            copyValue={b.inspection_address.street}
          >
            <input
              value={b.inspection_address.street}
              onChange={(e) =>
                onPatchStageB({
                  inspection_address: { ...b.inspection_address, street: e.target.value }
                })
              }
            />
          </FieldWithCrop>
          <div className="row-3">
            <FieldWithCrop
              label="City"
              crop={cropFor("inspection_city_zip")}
              onFocusCrop={onFocusCrop}
              copyValue={b.inspection_address.city}
            >
              <input
                value={b.inspection_address.city}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: { ...b.inspection_address, city: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="State (Default MI)"
              crop={cropFor("inspection_city_zip")}
              onFocusCrop={onFocusCrop}
              copyValue={b.inspection_address.state}
            >
              <input
                value={b.inspection_address.state}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: {
                      ...b.inspection_address,
                      state: e.target.value.toUpperCase(),
                      state_inferred: false
                    }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="ZIP Code" copyValue={b.inspection_address.zip_code}>
              <input
                value={b.inspection_address.zip_code}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: { ...b.inspection_address, zip_code: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
          </div>
          <div className="row-3">
            <FieldWithCrop
              label="Unit Type (Optional)"
              copyValue={b.inspection_address.unit_type}
            >
              <input
                value={b.inspection_address.unit_type}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: { ...b.inspection_address, unit_type: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="Unit # (Optional)" copyValue={b.inspection_address.unit_number}>
              <input
                value={b.inspection_address.unit_number}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: { ...b.inspection_address, unit_number: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Address Line 2 (Optional)"
              copyValue={b.inspection_address.address_line_2}
            >
              <input
                value={b.inspection_address.address_line_2}
                onChange={(e) =>
                  onPatchStageB({
                    inspection_address: {
                      ...b.inspection_address,
                      address_line_2: e.target.value
                    }
                  })
                }
              />
            </FieldWithCrop>
          </div>
        </div>
      )}

      {tab === "B4" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Applicant Name (Split into First / Middle / Last)"
            crop={cropFor("applicant_full_name")}
            onFocusCrop={onFocusCrop}
          >
            <div className="row-3">
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">First</span>
                  <CopyButton value={b.applicant_first_name} />
                </div>
                <input
                  placeholder="First Name"
                  value={b.applicant_first_name}
                  onChange={(e) => {
                    const nextFirst = e.target.value;
                    const full = [nextFirst, b.applicant_middle_name, b.applicant_last_name]
                      .filter(Boolean)
                      .join(" ")
                      .trim();
                    onPatchStageB({ applicant_first_name: nextFirst, applicant_full_name: full });
                  }}
                />
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">Middle</span>
                  <CopyButton value={b.applicant_middle_name} />
                </div>
                <input
                  placeholder="Middle (Optional)"
                  value={b.applicant_middle_name}
                  onChange={(e) => {
                    const nextMiddle = e.target.value;
                    const full = [b.applicant_first_name, nextMiddle, b.applicant_last_name]
                      .filter(Boolean)
                      .join(" ")
                      .trim();
                    onPatchStageB({ applicant_middle_name: nextMiddle, applicant_full_name: full });
                  }}
                />
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">Last</span>
                  <CopyButton value={b.applicant_last_name} />
                </div>
                <input
                  placeholder="Last Name"
                  value={b.applicant_last_name}
                  onChange={(e) => {
                    const nextLast = e.target.value;
                    const full = [b.applicant_first_name, b.applicant_middle_name, nextLast]
                      .filter(Boolean)
                      .join(" ")
                      .trim();
                    onPatchStageB({ applicant_last_name: nextLast, applicant_full_name: full });
                  }}
                />
              </div>
            </div>
          </FieldWithCrop>

          <FieldWithCrop
            label="Applicant Driver's License / PID"
            crop={cropFor("dln_number")}
            onFocusCrop={onFocusCrop}
            copyValue={b.has_dln ? b.dln_number : ""}
          >
            <div className="row-3">
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">Status</span>
                </div>
                <select
                  value={b.has_dln ? "yes" : "no"}
                  onChange={(e) => onPatchStageB({ has_dln: e.target.value === "yes" })}
                >
                  <option value="yes">Has DLN: Yes</option>
                  <option value="no">Has DLN: No</option>
                </select>
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">State</span>
                  <CopyButton value={b.has_dln ? b.dln_state : ""} />
                </div>
                <input
                  placeholder="State (MI)"
                  disabled={!b.has_dln}
                  value={b.dln_state}
                  onChange={(e) => onPatchStageB({ dln_state: e.target.value.toUpperCase() })}
                />
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">DLN / PID #</span>
                  <CopyButton value={b.has_dln ? b.dln_number : ""} />
                </div>
                <input
                  className="mono"
                  placeholder="DLN / PID #"
                  disabled={!b.has_dln}
                  value={b.dln_number}
                  onChange={(e) => onPatchStageB({ dln_number: e.target.value.toUpperCase() })}
                />
              </div>
            </div>
          </FieldWithCrop>
        </div>
      )}

      {tab === "B5" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Has Public VIN Plate? (Inverted from TR-13B 'Missing' Checkbox)"
            crop={cropFor("public_vin")}
            flags={flagsFor("public_vin")}
            onApplySuggestion={(sug) => onPatchStageB({ public_vin: sug })}
            onFocusCrop={onFocusCrop}
            copyValue={b.public_vin}
            badge={
              <span className="muted">
                Paper &quot;Missing&quot; box:{" "}
                <strong>{b.public_vin_plate_missing_checked ? "CHECKED" : "Unchecked"}</strong>
              </span>
            }
          >
            <div className="row-2">
              <select
                value={b.has_public_vin_plate ? "yes" : "no"}
                onChange={(e) =>
                  onPatchStageB({ has_public_vin_plate: e.target.value === "yes" })
                }
              >
                <option value="yes">Portal: Yes (Public VIN Plate Present)</option>
                <option value="no">Portal: No (Public VIN Plate Missing)</option>
              </select>
              <input
                className="mono"
                placeholder="Public VIN"
                value={b.public_vin}
                onChange={(e) => onPatchStageB({ public_vin: e.target.value.toUpperCase() })}
              />
            </div>
          </FieldWithCrop>

          {!b.has_public_vin_plate && (
            <FieldWithCrop
              label="Reason Given for Missing VIN Plate"
              crop={cropFor("missing_vin_plate_reason")}
              onFocusCrop={onFocusCrop}
              copyValue={b.missing_vin_plate_reason}
            >
              <input
                value={b.missing_vin_plate_reason}
                onChange={(e) => onPatchStageB({ missing_vin_plate_reason: e.target.value })}
              />
            </FieldWithCrop>
          )}

          <div className="row-2">
            <FieldWithCrop
              label="Engine Number"
              crop={cropFor("engine_number")}
              onFocusCrop={onFocusCrop}
              copyValue={b.engine_number}
            >
              <input
                className="mono"
                value={b.engine_number}
                onChange={(e) => onPatchStageB({ engine_number: e.target.value.toUpperCase() })}
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Unibody / Secondary VIN (Optional)"
              crop={cropFor("unibody_secondary_vin")}
              onFocusCrop={onFocusCrop}
              copyValue={b.unibody_secondary_vin}
            >
              <input
                className="mono"
                value={b.unibody_secondary_vin}
                onChange={(e) =>
                  onPatchStageB({ unibody_secondary_vin: e.target.value.toUpperCase() })
                }
              />
            </FieldWithCrop>
          </div>

          <div className="row-2">
            <FieldWithCrop
              label="Frame / Secondary VIN"
              crop={cropFor("frame_secondary_vin")}
              onFocusCrop={onFocusCrop}
              copyValue={b.frame_secondary_vin}
            >
              <input
                className="mono"
                value={b.frame_secondary_vin}
                onChange={(e) =>
                  onPatchStageB({ frame_secondary_vin: e.target.value.toUpperCase() })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Transmission Number"
              crop={cropFor("transmission_number")}
              onFocusCrop={onFocusCrop}
              copyValue={b.transmission_number}
            >
              <input
                className="mono"
                value={b.transmission_number}
                onChange={(e) =>
                  onPatchStageB({ transmission_number: e.target.value.toUpperCase() })
                }
              />
            </FieldWithCrop>
          </div>

          <FieldWithCrop
            label="VIN from Federal Certificate Label"
            crop={cropFor("federal_cert_label_vin")}
            onFocusCrop={onFocusCrop}
            copyValue={b.federal_cert_label_vin}
          >
            <input
              className="mono"
              value={b.federal_cert_label_vin}
              onChange={(e) =>
                onPatchStageB({ federal_cert_label_vin: e.target.value.toUpperCase() })
              }
            />
          </FieldWithCrop>
        </div>
      )}

      {tab === "B6" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Required Major Component Parts Labeling (Federal Theft Law)"
            crop={cropFor("requires_parts_labeling")}
            onFocusCrop={onFocusCrop}
          >
            <select
              value={b.requires_parts_labeling ? "yes" : "no"}
              onChange={(e) =>
                onPatchStageB({ requires_parts_labeling: e.target.value === "yes" })
              }
            >
              <option value="no">No</option>
              <option value="yes">Yes (Opens all 14 Component Part Boxes on Portal)</option>
            </select>
          </FieldWithCrop>

          {b.requires_parts_labeling && (
            <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <strong>14 Observed Major Component Part Numbers</strong>
              <div className="row-2">
                {b.parts_labeling_items.map((item, idx) => (
                  <FieldWithCrop
                    key={item.key}
                    label={item.label}
                    crop={cropFor(`part_${item.key}`)}
                    onFocusCrop={onFocusCrop}
                    copyValue={item.observed_number}
                  >
                    <input
                      className="mono"
                      value={item.observed_number}
                      onChange={(e) => {
                        const updated = b.parts_labeling_items.map((p, i) =>
                          i === idx ? { ...p, observed_number: e.target.value.toUpperCase() } : p
                        );
                        onPatchStageB({ parts_labeling_items: updated });
                      }}
                    />
                  </FieldWithCrop>
                ))}
              </div>
            </div>
          )}

          <FieldWithCrop
            label="Free-Form Comments"
            crop={cropFor("comments")}
            onFocusCrop={onFocusCrop}
            copyValue={b.comments}
          >
            <textarea
              rows={3}
              value={b.comments}
              onChange={(e) => onPatchStageB({ comments: e.target.value })}
            />
          </FieldWithCrop>
        </div>
      )}

      {tab === "B7" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Officer's Badge Number (Static Profile Default)"
            crop={cropFor("officer_badge_number")}
            onFocusCrop={onFocusCrop}
            copyValue={b.officer_badge_number || profile.badge_number}
          >
            <input
              placeholder={profile.badge_number || "Badge #"}
              value={b.officer_badge_number}
              onChange={(e) => onPatchStageB({ officer_badge_number: e.target.value })}
            />
          </FieldWithCrop>

          <FieldWithCrop
            label="SVI Number (Static Profile / Case)"
            crop={cropFor("svi_number")}
            onFocusCrop={onFocusCrop}
            copyValue={b.svi_number || profile.svi_number}
          >
            <input
              placeholder={profile.svi_number || "SVI #"}
              value={b.svi_number}
              onChange={(e) => onPatchStageB({ svi_number: e.target.value })}
            />
          </FieldWithCrop>

          <div className="card card-alt">
            <div className="split-field-head">
              <span className="muted">Officer Telephone # (Static Profile)</span>
              <CopyButton value={profile.telephone_number} />
            </div>
            <strong>{profile.telephone_number || "(Set in Officer Profile)"}</strong>
          </div>
        </div>
      )}
    </div>
  );
};

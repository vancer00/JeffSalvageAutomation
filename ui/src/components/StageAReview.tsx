import React, { useEffect, useState } from "react";
import type { InspectionCase, OfficerProfile, StageAData } from "../types";
import { FieldWithCrop } from "./FieldWithCrop";

interface StageAReviewProps {
  caseData: InspectionCase;
  profile: OfficerProfile;
  activePortalPage?: string;
  onPatchStageA: (patch: Record<string, unknown>) => void;
}

type StageATab = "A1" | "A2" | "A3" | "A4" | "RECEIPTS";

function formatUsPhoneInput(raw: string): string {
  const digits = raw.replace(/\D/g, "").replace(/^1(?=\d{10}$)/, "");
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  return raw;
}

export const StageAReview: React.FC<StageAReviewProps> = ({
  caseData,
  profile,
  activePortalPage,
  onPatchStageA
}) => {
  const a: StageAData = caseData.stage_a!;
  const [tab, setTab] = useState<StageATab>("A1");
  const [overrideComplaint, setOverrideComplaint] = useState(
    a.police_complaint_number_override !== null
  );

  useEffect(() => {
    if (activePortalPage && ["A1", "A2", "A3", "A4"].includes(activePortalPage)) {
      setTab(activePortalPage as StageATab);
    }
  }, [activePortalPage]);

  const flagsFor = (field: string) => caseData.flags.filter((f) => f.field === field);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="tabs">
        {(
          [
            ["A1", "P1: Owner"],
            ["A2", "P2: Officer"],
            ["A3", "P3: Address"],
            ["A4", "P4: Vehicle & DLN"],
            ["RECEIPTS", `Receipts Check (${a.receipt_parts.length})`]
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

      {tab === "A1" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Owner Phone Number (Quick-Paste from Email or Old TR-13A)"
            badge={
              <span className="muted">
                {a.owner_phone_source === "form"
                  ? "Extracted from older TR-13A"
                  : a.owner_phone
                    ? "Ready"
                    : "Unflagged on Rev. 08/26 — paste from email"}
              </span>
            }
          >
            <input
              placeholder="Paste phone number from applicant email..."
              value={a.owner_phone}
              onChange={(e) =>
                onPatchStageA({
                  owner_phone: formatUsPhoneInput(e.target.value),
                  owner_phone_source: "manual"
                })
              }
            />
          </FieldWithCrop>

          <FieldWithCrop
            label="Owner Name (Split cleanly from TR-13A Combined Box)"
            crop={caseData.crops.owner_name_and_dln}
            badge={
              <button
                type="button"
                className={a.ownership_type === "Business" ? "primary" : ""}
                style={{ fontSize: 11, padding: "2px 8px" }}
                onClick={() =>
                  onPatchStageA({
                    ownership_type: a.ownership_type === "Business" ? "Individual" : "Business"
                  })
                }
              >
                {a.ownership_type} (Click to toggle)
              </button>
            }
          >
            <input
              value={a.owner_name}
              onChange={(e) => onPatchStageA({ owner_name: e.target.value })}
            />
          </FieldWithCrop>
        </div>
      )}

      {tab === "A2" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="card card-alt">
            <div className="muted">Auto-filled from Officer Static Profile</div>
            <div className="row-2" style={{ marginTop: 6 }}>
              <div>
                <div className="muted">Officer&apos;s Agency</div>
                <strong>{profile.agency || "(Set in Officer Profile)"}</strong>
              </div>
              <div>
                <div className="muted">Officer&apos;s Rank</div>
                <strong>{profile.rank || "(Set in Officer Profile)"}</strong>
              </div>
            </div>
          </div>

          <FieldWithCrop
            label="Police Complaint Number"
            badge={
              <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 11 }}>
                <input
                  type="checkbox"
                  style={{ width: "auto" }}
                  checked={overrideComplaint}
                  onChange={(e) => {
                    const checked = e.target.checked;
                    setOverrideComplaint(checked);
                    onPatchStageA({
                      police_complaint_number_override: checked
                        ? profile.police_complaint_number
                        : null
                    });
                  }}
                />
                Override for this vehicle
              </label>
            }
          >
            <input
              disabled={!overrideComplaint}
              value={
                overrideComplaint
                  ? (a.police_complaint_number_override ?? "")
                  : profile.police_complaint_number
              }
              onChange={(e) =>
                onPatchStageA({ police_complaint_number_override: e.target.value })
              }
            />
          </FieldWithCrop>
        </div>
      )}

      {tab === "A3" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop label="Street Address" crop={caseData.crops.owner_street}>
            <input
              value={a.owner_address.street}
              onChange={(e) =>
                onPatchStageA({ owner_address: { ...a.owner_address, street: e.target.value } })
              }
            />
          </FieldWithCrop>
          <div className="row-3">
            <FieldWithCrop label="City" crop={caseData.crops.owner_city}>
              <input
                value={a.owner_address.city}
                onChange={(e) =>
                  onPatchStageA({ owner_address: { ...a.owner_address, city: e.target.value } })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="State" crop={caseData.crops.owner_state}>
              <input
                value={a.owner_address.state}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: {
                      ...a.owner_address,
                      state: e.target.value.toUpperCase(),
                      state_inferred: false
                    }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="ZIP Code" crop={caseData.crops.owner_zip}>
              <input
                value={a.owner_address.zip_code}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: { ...a.owner_address, zip_code: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
          </div>
          <div className="row-3">
            <FieldWithCrop label="Unit Type (Optional)">
              <input
                placeholder="APT / STE / UNIT"
                value={a.owner_address.unit_type}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: { ...a.owner_address, unit_type: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="Unit Number (Optional)">
              <input
                value={a.owner_address.unit_number}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: { ...a.owner_address, unit_number: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop label="Address Line 2 (Optional)">
              <input
                value={a.owner_address.address_line_2}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: { ...a.owner_address, address_line_2: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
          </div>
        </div>
      )}

      {tab === "A4" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Vehicle VIN"
            crop={caseData.crops.vin}
            flags={flagsFor("vin")}
            onApplySuggestion={(sug) => onPatchStageA({ vin: sug })}
            badge={
              a.mechanic_page3_vin ? (
                <span className="muted">
                  P3 Mechanic VIN:{" "}
                  <strong className="mono">{a.mechanic_page3_vin}</strong>
                </span>
              ) : undefined
            }
          >
            <input
              className="mono"
              value={a.vin}
              onChange={(e) => onPatchStageA({ vin: e.target.value.toUpperCase() })}
            />
          </FieldWithCrop>

          <div className="row-2">
            <FieldWithCrop label="Vehicle Title Number" crop={caseData.crops.title_number}>
              <input
                className="mono"
                value={a.title_number}
                onChange={(e) => onPatchStageA({ title_number: e.target.value })}
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Vehicle Title State"
              flags={flagsFor("title_state")}
              badge={
                a.title_state_inferred ? (
                  <button
                    type="button"
                    style={{
                      fontSize: 10,
                      padding: "2px 6px",
                      background: "var(--warning-soft)",
                      color: "var(--warning)"
                    }}
                    onClick={() => onPatchStageA({ title_state_inferred: false })}
                  >
                    Confirm {a.title_state}
                  </button>
                ) : (
                  <span className="date-confirm">Confirmed</span>
                )
              }
            >
              <input
                value={a.title_state}
                onChange={(e) =>
                  onPatchStageA({
                    title_state: e.target.value.toUpperCase(),
                    title_state_inferred: false
                  })
                }
              />
            </FieldWithCrop>
          </div>

          <FieldWithCrop
            label="Mechanic Certificate Number"
            crop={
              a.selected_mechanic_index === 1
                ? caseData.crops.mechanic_2_cert_number
                : caseData.crops.mechanic_1_cert_number
            }
            badge={
              a.mechanics.length > 1 ? (
                <select
                  style={{ width: "auto", fontSize: 11 }}
                  value={a.selected_mechanic_index}
                  onChange={(e) => {
                    const idx = Number(e.target.value);
                    onPatchStageA({
                      selected_mechanic_index: idx,
                      mechanic_number: a.mechanics[idx]?.certificate_number ?? ""
                    });
                  }}
                >
                  {a.mechanics.map((m, i) => (
                    <option key={i} value={i}>
                      Mechanic {i + 1}: {m.printed_name || m.certificate_number}
                    </option>
                  ))}
                </select>
              ) : undefined
            }
          >
            <input
              className="mono"
              value={a.mechanic_number}
              onChange={(e) => onPatchStageA({ mechanic_number: e.target.value })}
            />
          </FieldWithCrop>

          <FieldWithCrop
            label="Applicant Driver's License / State ID (Always collected — even for Businesses)"
            crop={caseData.crops.owner_name_and_dln}
          >
            <div className="row-3">
              <select
                value={a.has_dln ? "yes" : "no"}
                onChange={(e) => onPatchStageA({ has_dln: e.target.value === "yes" })}
              >
                <option value="yes">Has DLN/PID: Yes</option>
                <option value="no">Has DLN/PID: No</option>
              </select>
              <input
                placeholder="State (MI)"
                disabled={!a.has_dln}
                value={a.dln_state}
                onChange={(e) => onPatchStageA({ dln_state: e.target.value.toUpperCase() })}
              />
              <input
                className="mono"
                placeholder="DLN / PID #"
                disabled={!a.has_dln}
                value={a.applicant_dln}
                onChange={(e) =>
                  onPatchStageA({
                    applicant_dln: e.target.value.toUpperCase(),
                    ...(a.dln_state === "MI" ? { mi_dln: e.target.value.toUpperCase() } : {})
                  })
                }
              />
            </div>
          </FieldWithCrop>
        </div>
      )}

      {tab === "RECEIPTS" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="muted">
            Lightweight side-by-side eyeball check: TR-13A documented repairs (left) vs. attached
            receipt parts (right).
          </div>
          <div className="eyeball-grid">
            <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <strong>TR-13A Documented Repairs</strong>
              <div>
                <div className="muted">Part 2 Explanation</div>
                <div>{a.tr13a_repairs_explanation || <em>(None extracted)</em>}</div>
              </div>
              {a.tr13a_part4_repairs_inspected && (
                <div>
                  <div className="muted">Part 4 Mechanic Inspected</div>
                  <div>{a.tr13a_part4_repairs_inspected}</div>
                </div>
              )}
              <div>
                <div className="muted">Part 3 Major Component Parts ({a.tr13a_major_parts.length})</div>
                {a.tr13a_major_parts.length === 0 ? (
                  <div className="muted">No Part 3 rows extracted.</div>
                ) : (
                  <ul style={{ margin: "4px 0", paddingLeft: 16 }}>
                    {a.tr13a_major_parts.map((row, idx) => (
                      <li key={idx}>
                        <strong>{row.part_name}</strong>
                        {row.year || row.make ? ` (${row.year} ${row.make})` : ""}
                        {row.vin_or_id ? ` — ${row.vin_or_id}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
              <strong>Attached Receipt Parts ({a.receipt_parts.length})</strong>
              {a.receipt_parts.length === 0 ? (
                <div className="muted">
                  No receipt parts attached yet. Drop receipts onto this case or attach from the
                  Unassigned Receipts tray.
                </div>
              ) : (
                <ul style={{ margin: "4px 0", paddingLeft: 16 }}>
                  {a.receipt_parts.map((item, idx) => (
                    <li key={idx}>
                      <strong>{item.part_name}</strong>
                      {item.seller ? ` — ${item.seller}` : ""}
                      {item.invoice_or_donor_vin ? (
                        <span className="muted"> ({item.invoice_or_donor_vin})</span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

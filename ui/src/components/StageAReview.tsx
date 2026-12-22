import React, { useEffect, useState } from "react";
import type {
  FieldCropMeta,
  InspectionCase,
  OfficerProfile,
  ReceiptReconciliation,
  StageAData
} from "../types";
import { CopyButton, FieldWithCrop } from "./FieldWithCrop";

interface StageAReviewProps {
  caseData: InspectionCase;
  profile: OfficerProfile;
  reconciliation?: ReceiptReconciliation | null;
  activePortalPage?: string;
  onPatchStageA: (patch: Record<string, unknown>) => void;
  onFocusCrop?: (crop: FieldCropMeta, label: string) => void;
  onJumpToDocument?: (documentId: string, pageIndex: number, label: string) => void;
}

type StageATab = "A1" | "A2" | "A3" | "A4" | "RECEIPTS";

function formatUsPhoneInput(raw: string): string {
  const digits = raw.replace(/\D/g, "").replace(/^1(?=\d{10}$)/, "");
  if (digits.length === 10) {
    return `(${digits.slice(0, 3)}) ${digits.slice(3, 6)}-${digits.slice(6)}`;
  }
  return raw;
}

function splitFullNameClient(fullName: string): { first: string; middle: string; last: string } {
  const tokens = fullName.trim().split(/\s+/).filter(Boolean);
  if (tokens.length === 0) return { first: "", middle: "", last: "" };
  if (tokens.length === 1) return { first: tokens[0], middle: "", last: "" };
  if (tokens.length === 2) return { first: tokens[0], middle: "", last: tokens[1] };
  return {
    first: tokens[0],
    middle: tokens.slice(1, -1).join(" "),
    last: tokens[tokens.length - 1]
  };
}

export const StageAReview: React.FC<StageAReviewProps> = ({
  caseData,
  profile,
  reconciliation,
  activePortalPage,
  onPatchStageA,
  onFocusCrop,
  onJumpToDocument
}) => {
  const a: StageAData = caseData.stage_a!;
  const [tab, setTab] = useState<StageATab>("A1");
  const cropFor = (field: string): FieldCropMeta | undefined =>
    caseData.crops[`stage_a:${field}`] ?? caseData.crops[field];

  const docPageCount = (docId: string): number =>
    caseData.documents.find((d) => d.document_id === docId)?.page_count ?? 1;

  const tr13aDoc = caseData.documents.find((d) => d.kind.startsWith("TR-13A"));

  const handleJumpNote = (
    cropKey: "repairs_explanation" | "part4_repairs_inspected",
    fallbackPageIndex: number,
    label: string
  ) => {
    const crop = cropFor(cropKey);
    if (crop && onFocusCrop) {
      onFocusCrop(crop, label);
      return;
    }
    if (tr13aDoc && onJumpToDocument) {
      const clampedPage = Math.min(fallbackPageIndex, Math.max(0, tr13aDoc.page_count - 1));
      onJumpToDocument(tr13aDoc.document_id, clampedPage, label);
    }
  };

  useEffect(() => {
    if (activePortalPage && ["A1", "A2", "A3", "A4"].includes(activePortalPage)) {
      setTab(activePortalPage as StageATab);
    }
  }, [activePortalPage]);

  const flagsFor = (field: string) => caseData.flags.filter((f) => f.field === field);

  const missingReceiptsCount = reconciliation?.missing_count ?? 0;

  const handleToggleOwnership = () => {
    const nextType = a.ownership_type === "Business" ? "Individual" : "Business";
    if (nextType === "Individual" && !a.owner_first_name && !a.owner_last_name && a.owner_name) {
      const sp = splitFullNameClient(a.owner_name);
      onPatchStageA({
        ownership_type: nextType,
        owner_first_name: sp.first,
        owner_middle_name: sp.middle,
        owner_last_name: sp.last
      });
    } else {
      onPatchStageA({ ownership_type: nextType });
    }
  };

  const handleIndividualNameChange = (
    part: "owner_first_name" | "owner_middle_name" | "owner_last_name",
    value: string
  ) => {
    const nextFirst = part === "owner_first_name" ? value : a.owner_first_name;
    const nextMiddle = part === "owner_middle_name" ? value : a.owner_middle_name;
    const nextLast = part === "owner_last_name" ? value : a.owner_last_name;
    const combined = [nextFirst, nextMiddle, nextLast].filter(Boolean).join(" ").trim();
    onPatchStageA({
      [part]: value,
      owner_name: combined
    });
  };

  const toggleManualVerified = (rowKey: string) => {
    const existing = new Set(a.verified_part_keys ?? []);
    if (existing.has(rowKey)) existing.delete(rowKey);
    else existing.add(rowKey);
    onPatchStageA({ verified_part_keys: Array.from(existing) });
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="tabs">
        {(
          [
            ["A1", "P1: Owner"],
            ["A2", "P2: Officer"],
            ["A3", "P3: Address"],
            ["A4", "P4: Vehicle & DLN"],
            [
              "RECEIPTS",
              missingReceiptsCount > 0
                ? `Receipts (${missingReceiptsCount} missing)`
                : `Receipts Check (${a.receipt_parts.length})`
            ]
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
            copyValue={a.owner_phone}
            badge={
              <span className="muted">
                {a.owner_phone_source === "form"
                  ? "Extracted from older TR-13A"
                  : a.owner_phone
                    ? "Ready"
                    : "Paste from applicant email if missing on Rev. 08/26"}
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
            label={
              a.ownership_type === "Business"
                ? "Business / Owner Name (Split from TR-13A Combined Box)"
                : "Individual Owner Name — First / Middle / Last (Split from TR-13A Box)"
            }
            crop={cropFor("owner_name_and_dln")}
            onFocusCrop={onFocusCrop}
            copyValue={a.ownership_type === "Business" ? a.owner_name : undefined}
            badge={
              <button
                type="button"
                className={a.ownership_type === "Business" ? "primary" : ""}
                style={{ fontSize: 11, padding: "2px 8px" }}
                onClick={handleToggleOwnership}
              >
                {a.ownership_type} (Click to toggle)
              </button>
            }
          >
            {a.ownership_type === "Business" ? (
              <input
                placeholder="Business Name"
                value={a.owner_name}
                onChange={(e) => onPatchStageA({ owner_name: e.target.value })}
              />
            ) : (
              <div className="row-3">
                <div className="split-field-col">
                  <div className="split-field-head">
                    <span className="muted">First</span>
                    <CopyButton value={a.owner_first_name} />
                  </div>
                  <input
                    placeholder="First Name"
                    value={a.owner_first_name}
                    onChange={(e) =>
                      handleIndividualNameChange("owner_first_name", e.target.value)
                    }
                  />
                </div>
                <div className="split-field-col">
                  <div className="split-field-head">
                    <span className="muted">Middle</span>
                    <CopyButton value={a.owner_middle_name} />
                  </div>
                  <input
                    placeholder="Middle (Optional)"
                    value={a.owner_middle_name}
                    onChange={(e) =>
                      handleIndividualNameChange("owner_middle_name", e.target.value)
                    }
                  />
                </div>
                <div className="split-field-col">
                  <div className="split-field-head">
                    <span className="muted">Last</span>
                    <CopyButton value={a.owner_last_name} />
                  </div>
                  <input
                    placeholder="Last Name"
                    value={a.owner_last_name}
                    onChange={(e) =>
                      handleIndividualNameChange("owner_last_name", e.target.value)
                    }
                  />
                </div>
              </div>
            )}
          </FieldWithCrop>
        </div>
      )}

      {tab === "A2" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <div className="card card-alt">
            <div className="muted">Auto-filled from Officer Static Profile</div>
            <div className="row-2" style={{ marginTop: 6 }}>
              <div>
                <div className="split-field-head">
                  <span className="muted">Officer&apos;s Agency</span>
                  <CopyButton value={profile.agency} />
                </div>
                <strong>{profile.agency || "(Set in Officer Profile)"}</strong>
              </div>
              <div>
                <div className="split-field-head">
                  <span className="muted">Officer&apos;s Rank</span>
                  <CopyButton value={profile.rank} />
                </div>
                <strong>{profile.rank || "(Set in Officer Profile)"}</strong>
              </div>
            </div>
          </div>

          <FieldWithCrop
            label="Police Complaint Number (Handwritten on Title if Present)"
            crop={cropFor("police_complaint_number")}
            onFocusCrop={onFocusCrop}
            copyValue={a.police_complaint_number}
          >
            <input
              className="mono"
              placeholder="Enter per-case complaint # (if handwritten on title)..."
              value={a.police_complaint_number}
              onChange={(e) => onPatchStageA({ police_complaint_number: e.target.value })}
            />
          </FieldWithCrop>
        </div>
      )}

      {tab === "A3" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <FieldWithCrop
            label="Street Address"
            crop={cropFor("owner_street")}
            onFocusCrop={onFocusCrop}
            copyValue={a.owner_address.street}
          >
            <input
              value={a.owner_address.street}
              onChange={(e) =>
                onPatchStageA({ owner_address: { ...a.owner_address, street: e.target.value } })
              }
            />
          </FieldWithCrop>
          <div className="row-3">
            <FieldWithCrop
              label="City"
              crop={cropFor("owner_city")}
              onFocusCrop={onFocusCrop}
              copyValue={a.owner_address.city}
            >
              <input
                value={a.owner_address.city}
                onChange={(e) =>
                  onPatchStageA({ owner_address: { ...a.owner_address, city: e.target.value } })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="State"
              crop={cropFor("owner_state")}
              onFocusCrop={onFocusCrop}
              copyValue={a.owner_address.state}
            >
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
            <FieldWithCrop
              label="ZIP Code"
              crop={cropFor("owner_zip")}
              onFocusCrop={onFocusCrop}
              copyValue={a.owner_address.zip_code}
            >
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
            <FieldWithCrop label="Unit Type (Optional)" copyValue={a.owner_address.unit_type}>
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
            <FieldWithCrop label="Unit Number (Optional)" copyValue={a.owner_address.unit_number}>
              <input
                value={a.owner_address.unit_number}
                onChange={(e) =>
                  onPatchStageA({
                    owner_address: { ...a.owner_address, unit_number: e.target.value }
                  })
                }
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Address Line 2 (Optional)"
              copyValue={a.owner_address.address_line_2}
            >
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
            crop={cropFor("vin")}
            flags={flagsFor("vin")}
            onApplySuggestion={(sug) => onPatchStageA({ vin: sug })}
            onFocusCrop={onFocusCrop}
            copyValue={a.vin}
            badge={
              a.mechanic_page3_vin ? (
                <span className="muted">
                  P3 VIN: <strong className="mono">{a.mechanic_page3_vin}</strong>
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
            <FieldWithCrop
              label="Vehicle Title Number"
              crop={cropFor("title_number")}
              onFocusCrop={onFocusCrop}
              copyValue={a.title_number}
            >
              <input
                className="mono"
                value={a.title_number}
                onChange={(e) => onPatchStageA({ title_number: e.target.value })}
              />
            </FieldWithCrop>
            <FieldWithCrop
              label="Vehicle Title State"
              crop={cropFor("title_state")}
              onFocusCrop={onFocusCrop}
              copyValue={a.title_state}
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
                ? cropFor("mechanic_2_cert_number")
                : cropFor("mechanic_1_cert_number")
            }
            onFocusCrop={onFocusCrop}
            copyValue={a.mechanic_number}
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
            crop={cropFor("owner_name_and_dln")}
            onFocusCrop={onFocusCrop}
            copyValue={a.has_dln ? a.applicant_dln : ""}
          >
            <div className="row-3">
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">Status</span>
                </div>
                <select
                  value={a.has_dln ? "yes" : "no"}
                  onChange={(e) => {
                    const has = e.target.value === "yes";
                    onPatchStageA({
                      has_dln: has,
                      mi_dln: has && a.dln_state === "MI" ? a.applicant_dln : ""
                    });
                  }}
                >
                  <option value="yes">Has DLN/PID: Yes</option>
                  <option value="no">Has DLN/PID: No</option>
                </select>
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">State</span>
                  <CopyButton value={a.has_dln ? a.dln_state : ""} />
                </div>
                <input
                  placeholder="State (MI)"
                  disabled={!a.has_dln}
                  value={a.dln_state}
                  onChange={(e) => {
                    const st = e.target.value.toUpperCase();
                    onPatchStageA({
                      dln_state: st,
                      mi_dln: a.has_dln && st.trim() === "MI" ? a.applicant_dln : ""
                    });
                  }}
                />
              </div>
              <div className="split-field-col">
                <div className="split-field-head">
                  <span className="muted">DLN / PID #</span>
                  <CopyButton value={a.has_dln ? a.applicant_dln : ""} />
                </div>
                <input
                  className="mono"
                  placeholder="DLN / PID #"
                  disabled={!a.has_dln}
                  value={a.applicant_dln}
                  onChange={(e) => {
                    const dln = e.target.value.toUpperCase();
                    onPatchStageA({
                      applicant_dln: dln,
                      mi_dln: a.has_dln && a.dln_state === "MI" ? dln : ""
                    });
                  }}
                />
              </div>
            </div>
          </FieldWithCrop>
        </div>
      )}

      {tab === "RECEIPTS" && (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          {reconciliation?.no_repairs_title_expected ? (
            <div className="card card-alt">
              <strong>No Repairs / Parts Listed on TR-13A</strong>
              <div className="muted" style={{ marginTop: 4 }}>
                No repairs or receipts were found for this packet — verify the attached Vehicle
                Title PDF instead.
              </div>
            </div>
          ) : (
            <>
              <div className="recon-summary">
                <span className="pill pill-ready">
                  Matched: {reconciliation?.matched_count ?? 0}
                </span>
                <span
                  className={`pill ${(reconciliation?.missing_count ?? 0) > 0 ? "pill-waking" : "pill-ready"}`}
                >
                  Missing Receipt: {reconciliation?.missing_count ?? 0}
                </span>
                {(reconciliation?.verified_manually_count ?? 0) > 0 && (
                  <span className="pill pill-stage-a">
                    Verified Manually: {reconciliation?.verified_manually_count}
                  </span>
                )}
                <span className="pill pill-manual">
                  Extra Receipt Items: {reconciliation?.extra_count ?? 0}
                </span>
              </div>

              {(reconciliation?.rows ?? []).length === 0 ? (
                <div className="muted">
                  No Part 3 component rows or Part 2 major component parts extracted yet.
                </div>
              ) : (
                <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  {(reconciliation?.rows ?? []).map((row) => {
                    const cls =
                      row.status === "matched"
                        ? "recon-matched"
                        : row.status === "verified_manually"
                          ? "recon-verified"
                          : "recon-missing";
                    return (
                      <div key={row.row_key} className={`recon-row ${cls}`}>
                        <div>
                          <div style={{ fontWeight: 700, fontSize: 12 }}>{row.tr13a_label}</div>
                          <div className="muted">
                            {row.source === "part3_table" ? "TR-13A Part 3" : "TR-13A Part 2"}
                            {row.tr13a_detail ? ` • ${row.tr13a_detail}` : ""}
                          </div>
                        </div>

                        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                          {row.status === "matched" && row.matched_receipt ? (
                            <>
                              <div style={{ fontWeight: 700, color: "var(--success)" }}>
                                ✓ {row.matched_receipt.part_name}
                              </div>
                              <div className="muted">
                                {row.matched_receipt.seller || "Seller not listed"}
                                {row.matched_receipt.invoice_or_donor_vin
                                  ? ` • ${row.matched_receipt.invoice_or_donor_vin}`
                                  : ""}
                              </div>
                              {row.matched_receipt.source_document_id && onJumpToDocument && (
                                <div>
                                  <button
                                    type="button"
                                    style={{ fontSize: 10, padding: "2px 6px" }}
                                    onClick={() =>
                                      onJumpToDocument(
                                        row.matched_receipt!.source_document_id,
                                        row.matched_receipt!.source_page_index ?? 0,
                                        row.matched_receipt!.part_name
                                      )
                                    }
                                  >
                                    {docPageCount(row.matched_receipt.source_document_id) > 1 ||
                                    (row.matched_receipt.source_page_index ?? 0) > 0
                                      ? `View Receipt PDF (p. ${(row.matched_receipt.source_page_index ?? 0) + 1})`
                                      : "View Receipt PDF"}
                                  </button>
                                </div>
                              )}
                            </>
                          ) : (
                            <>
                              <div
                                style={{
                                  fontWeight: 700,
                                  color:
                                    row.status === "verified_manually"
                                      ? "var(--primary)"
                                      : "var(--warning)"
                                }}
                              >
                                {row.status === "verified_manually"
                                  ? "✓ Verified manually"
                                  : "No matching receipt found"}
                              </div>
                              <label
                                style={{
                                  display: "inline-flex",
                                  alignItems: "center",
                                  gap: 5,
                                  fontSize: 11,
                                  cursor: "pointer"
                                }}
                              >
                                <input
                                  type="checkbox"
                                  style={{ width: "auto" }}
                                  checked={row.status === "verified_manually"}
                                  onChange={() => toggleManualVerified(row.row_key)}
                                />
                                Mark verified manually
                              </label>
                            </>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {(reconciliation?.extra_receipt_items ?? []).length > 0 && (
                <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                  <strong>Extra / Unmatched Receipt Items ({reconciliation!.extra_count})</strong>
                  <ul style={{ margin: "4px 0", paddingLeft: 16 }}>
                    {reconciliation!.extra_receipt_items.map((item, idx) => (
                      <li key={idx}>
                        <strong>{item.part_name}</strong>
                        {item.seller ? ` — ${item.seller}` : ""}
                        {item.invoice_or_donor_vin ? (
                          <span className="muted"> ({item.invoice_or_donor_vin})</span>
                        ) : null}
                        {item.source_document_id && onJumpToDocument && (
                          <button
                            type="button"
                            style={{ fontSize: 10, padding: "1px 5px", marginLeft: 6 }}
                            onClick={() =>
                              onJumpToDocument(
                                item.source_document_id,
                                item.source_page_index ?? 0,
                                item.part_name
                              )
                            }
                          >
                            {docPageCount(item.source_document_id) > 1 ||
                            (item.source_page_index ?? 0) > 0
                              ? `View PDF (p. ${(item.source_page_index ?? 0) + 1})`
                              : "View PDF"}
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </>
          )}

          <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div className="notes-section-header">TR-13A Repair Notes (Reference)</div>

            <div className="note-entry">
              <div className="note-entry-header">
                <span className="note-location-badge">TR-13A Page 1 · Part 2 Explanation</span>
                <div className="note-entry-actions">
                  <CopyButton value={a.tr13a_repairs_explanation} />
                  {(cropFor("repairs_explanation") || tr13aDoc) &&
                    (onFocusCrop || onJumpToDocument) && (
                      <button
                        type="button"
                        style={{ fontSize: 10, padding: "2px 6px" }}
                        onClick={() =>
                          handleJumpNote(
                            "repairs_explanation",
                            0,
                            "TR-13A Part 2 Repair Explanation"
                          )
                        }
                      >
                        View in PDF (p. 1)
                      </button>
                    )}
                </div>
              </div>
              <div className="note-entry-body">
                {a.tr13a_repairs_explanation || <em className="muted">(None extracted)</em>}
              </div>
            </div>

            {a.tr13a_part4_repairs_inspected && (
              <div className="note-entry">
                <div className="note-entry-header">
                  <span className="note-location-badge">
                    TR-13A Page 3 · Part 4 Mechanic Inspected
                  </span>
                  <div className="note-entry-actions">
                    <CopyButton value={a.tr13a_part4_repairs_inspected} />
                    {(cropFor("part4_repairs_inspected") || tr13aDoc) &&
                      (onFocusCrop || onJumpToDocument) && (
                        <button
                          type="button"
                          style={{ fontSize: 10, padding: "2px 6px" }}
                          onClick={() =>
                            handleJumpNote(
                              "part4_repairs_inspected",
                              2,
                              "TR-13A Part 4 Mechanic Inspected"
                            )
                          }
                        >
                          View in PDF (p. 3)
                        </button>
                      )}
                  </div>
                </div>
                <div className="note-entry-body">{a.tr13a_part4_repairs_inspected}</div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};

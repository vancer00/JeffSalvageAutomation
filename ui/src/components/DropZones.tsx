import React, { useRef, useState } from "react";
import type { InspectionCase, UnassignedReceipt } from "../types";

interface DropZonesProps {
  busy: boolean;
  onUploadSingleCase: (files: File[]) => void;
  onUploadBulkBatch: (files: File[]) => void;
  unassignedReceipts: UnassignedReceipt[];
  stageACases: InspectionCase[];
  onAssignReceipt: (caseId: string, receiptId: string) => void;
}

export const DropZones: React.FC<DropZonesProps> = ({
  busy,
  onUploadSingleCase,
  onUploadBulkBatch,
  unassignedReceipts,
  stageACases,
  onAssignReceipt
}) => {
  const singleRef = useRef<HTMLInputElement>(null);
  const bulkRef = useRef<HTMLInputElement>(null);
  const [dragTarget, setDragTarget] = useState<"single" | "bulk" | null>(null);
  const [selectedCaseByReceipt, setSelectedCaseByReceipt] = useState<Record<string, string>>({});

  const handleDrop = (target: "single" | "bulk", e: React.DragEvent) => {
    e.preventDefault();
    setDragTarget(null);
    const files = Array.from(e.dataTransfer.files);
    if (!files.length || busy) return;
    if (target === "single") onUploadSingleCase(files);
    else onUploadBulkBatch(files);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="dropzone-grid">
        <div
          className={`dropzone ${dragTarget === "single" ? "drag-over" : ""} ${busy ? "disabled-busy" : ""}`}
          onClick={() => !busy && singleRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragTarget("single");
          }}
          onDragLeave={() => setDragTarget(null)}
          onDrop={(e) => handleDrop("single", e)}
        >
          <div className="dropzone-title">+ New Vehicle Case</div>
          <div className="dropzone-sub">Drop 1 vehicle&apos;s PDFs together</div>
          <input
            ref={singleRef}
            type="file"
            multiple
            accept=".pdf,image/*"
            style={{ display: "none" }}
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) onUploadSingleCase(files);
            }}
          />
        </div>

        <div
          className={`dropzone ${dragTarget === "bulk" ? "drag-over" : ""} ${busy ? "disabled-busy" : ""}`}
          onClick={() => !busy && bulkRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragTarget("bulk");
          }}
          onDragLeave={() => setDragTarget(null)}
          onDrop={(e) => handleDrop("bulk", e)}
        >
          <div className="dropzone-title">Bulk Batch Drop</div>
          <div className="dropzone-sub">Auto-group nightly pile</div>
          <input
            ref={bulkRef}
            type="file"
            multiple
            accept=".pdf,image/*"
            style={{ display: "none" }}
            onChange={(e) => {
              const files = Array.from(e.target.files ?? []);
              e.target.value = "";
              if (files.length) onUploadBulkBatch(files);
            }}
          />
        </div>
      </div>

      {busy && (
        <div
          style={{
            background: "var(--extraction-bg)",
            color: "#ffffff",
            borderRadius: 6,
            padding: "8px 10px",
            display: "flex",
            alignItems: "center",
            gap: 8,
            fontWeight: 600,
            fontSize: 12
          }}
        >
          <span className="spinner" />
          <span>Processing PDFs on server — please wait...</span>
        </div>
      )}

      {unassignedReceipts.length > 0 && (
        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ fontWeight: 700, fontSize: 12, color: "var(--warning)" }}>
            Unassigned Receipts ({unassignedReceipts.length})
          </div>
          {unassignedReceipts.map((r) => {
            const targetId = selectedCaseByReceipt[r.receipt_id] || stageACases[0]?.case_id || "";
            return (
              <div
                key={r.receipt_id}
                draggable
                onDragStart={(e) => e.dataTransfer.setData("text/receipt-id", r.receipt_id)}
                className="card"
                style={{ padding: 6, display: "flex", flexDirection: "column", gap: 4 }}
              >
                <div style={{ fontWeight: 600, fontSize: 11 }}>{r.document.filename}</div>
                <div className="muted">
                  {r.seller_hint ? `${r.seller_hint} • ` : ""}
                  {r.extracted_parts.length} part(s)
                </div>
                {stageACases.length > 0 && (
                  <div style={{ display: "flex", gap: 4 }}>
                    <select
                      value={targetId}
                      onChange={(e) =>
                        setSelectedCaseByReceipt((prev) => ({
                          ...prev,
                          [r.receipt_id]: e.target.value
                        }))
                      }
                    >
                      {stageACases.map((c) => (
                        <option key={c.case_id} value={c.case_id}>
                          {c.display_label || c.case_id}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      className="primary"
                      onClick={() => targetId && onAssignReceipt(targetId, r.receipt_id)}
                    >
                      Attach
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

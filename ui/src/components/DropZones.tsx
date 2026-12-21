import React, { useRef, useState } from "react";
import type { InspectionCase, QueuedExtractionJob, UnassignedReceipt } from "../types";

interface DropZonesProps {
  extractionQueue: QueuedExtractionJob[];
  onUploadSingleCase: (files: File[]) => void;
  onUploadBulkBatch: (files: File[]) => void;
  onCancelQueuedJob: (jobId: string) => void;
  unassignedReceipts: UnassignedReceipt[];
  stageACases: InspectionCase[];
  onAssignReceipt: (caseId: string, receiptId: string) => void;
}

export const DropZones: React.FC<DropZonesProps> = ({
  extractionQueue,
  onUploadSingleCase,
  onUploadBulkBatch,
  onCancelQueuedJob,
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
    if (!files.length) return;
    if (target === "single") onUploadSingleCase(files);
    else onUploadBulkBatch(files);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
      <div className="dropzone-grid">
        <div
          className={`dropzone ${dragTarget === "single" ? "drag-over" : ""}`}
          onClick={() => singleRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragTarget("single");
          }}
          onDragLeave={() => setDragTarget(null)}
          onDrop={(e) => handleDrop("single", e)}
        >
          <div className="dropzone-title">+ New Vehicle Case</div>
          <div className="dropzone-sub">
            {extractionQueue.length > 0
              ? "Drop anytime to queue next vehicle"
              : "Drop 1 vehicle's PDFs together"}
          </div>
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
          className={`dropzone ${dragTarget === "bulk" ? "drag-over" : ""}`}
          onClick={() => bulkRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault();
            setDragTarget("bulk");
          }}
          onDragLeave={() => setDragTarget(null)}
          onDrop={(e) => handleDrop("bulk", e)}
        >
          <div className="dropzone-title">Bulk Batch Drop</div>
          <div className="dropzone-sub">
            {extractionQueue.length > 0 ? "Queue another pile" : "Auto-group nightly pile"}
          </div>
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

      {extractionQueue.length > 0 && (
        <div className="extraction-queue-card" role="status" aria-live="polite">
          <div className="extraction-queue-header">
            <span>Extraction Queue ({extractionQueue.length})</span>
            <span className="muted">You can drop more vehicles anytime</span>
          </div>
          {extractionQueue.map((job, idx) => {
            const isActive = job.status === "extracting";
            const summary =
              job.filenames.length <= 2
                ? job.filenames.join(", ")
                : `${job.filenames.slice(0, 2).join(", ")} +${job.filenames.length - 2} more`;
            return (
              <div
                key={job.job_id}
                className={`extraction-job-row ${isActive ? "active" : ""}`}
              >
                <div className="extraction-job-top">
                  <div style={{ display: "flex", alignItems: "center", gap: 6, minWidth: 0 }}>
                    {isActive ? (
                      <span className="spinner spinner-dark" />
                    ) : (
                      <span className="pill pill-stage-a">Queued #{idx}</span>
                    )}
                    <strong style={{ fontSize: 11.5 }}>
                      {isActive
                        ? job.mode === "batch"
                          ? "Extracting Batch"
                          : "Extracting Case"
                        : job.mode === "batch"
                          ? "Pending Batch"
                          : "Pending Case"}
                    </strong>
                  </div>
                  {isActive ? (
                    <span className="pill pill-ready">
                      {Math.max(5, Math.min(100, Math.round((job.progress || 0.05) * 100)))}%
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="danger"
                      style={{ fontSize: 10, padding: "1px 6px" }}
                      onClick={() => onCancelQueuedJob(job.job_id)}
                    >
                      Cancel
                    </button>
                  )}
                </div>
                <div className="extraction-job-files" title={job.filenames.join(", ")}>
                  {summary} ({job.file_count} file{job.file_count === 1 ? "" : "s"})
                </div>
                {isActive && <div className="muted">{job.step}</div>}
              </div>
            );
          })}
        </div>
      )}

      {unassignedReceipts.length > 0 && (
        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
          <div style={{ fontWeight: 700, fontSize: 12, color: "var(--warning)" }}>
            Unassigned Receipts ({unassignedReceipts.length})
          </div>
          {unassignedReceipts.map((r) => {
            const storedTarget = selectedCaseByReceipt[r.receipt_id];
            const validStored = storedTarget && stageACases.some((c) => c.case_id === storedTarget);
            const targetId = validStored ? storedTarget : (stageACases[0]?.case_id ?? "");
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

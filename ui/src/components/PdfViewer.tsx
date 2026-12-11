import React, { useState } from "react";
import { assetUrl } from "../api";
import type { DocumentArtifact } from "../types";

interface PdfViewerProps {
  documents: DocumentArtifact[];
}

export const PdfViewer: React.FC<PdfViewerProps> = ({ documents }) => {
  const [selectedDocIdx, setSelectedDocIdx] = useState(0);
  const [selectedPageIdx, setSelectedPageIdx] = useState(0);
  const [zoom, setZoom] = useState(100);

  const safeDocIdx = Math.min(selectedDocIdx, Math.max(0, documents.length - 1));
  const doc = documents[safeDocIdx];
  const pages = doc?.page_image_urls ?? [];
  const safePageIdx = Math.min(selectedPageIdx, Math.max(0, pages.length - 1));
  const currentUrl = pages[safePageIdx] ? assetUrl(pages[safePageIdx]) : "";

  if (!documents.length) {
    return (
      <div className="card card-alt" style={{ textAlign: "center", padding: 24 }}>
        <div style={{ fontWeight: 600 }}>No PDF pages loaded</div>
        <div className="muted">Drop a TR-13A, TR-13B, Receipt, or Vehicle Title PDF to begin.</div>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", gap: 6 }}>
      <div className="pdf-toolbar">
        <div style={{ display: "flex", gap: 4, flexWrap: "wrap", alignItems: "center" }}>
          <select
            style={{ width: "auto", maxWidth: 210 }}
            value={safeDocIdx}
            onChange={(e) => {
              setSelectedDocIdx(Number(e.target.value));
              setSelectedPageIdx(0);
            }}
          >
            {documents.map((d, i) => (
              <option key={d.document_id} value={i}>
                {d.filename} ({d.kind})
              </option>
            ))}
          </select>
          {pages.length > 1 && (
            <>
              <button
                type="button"
                disabled={safePageIdx <= 0}
                onClick={() => setSelectedPageIdx((p) => Math.max(0, p - 1))}
              >
                Prev Pg
              </button>
              <span className="muted">
                Pg {safePageIdx + 1}/{pages.length}
              </span>
              <button
                type="button"
                disabled={safePageIdx >= pages.length - 1}
                onClick={() => setSelectedPageIdx((p) => Math.min(pages.length - 1, p + 1))}
              >
                Next Pg
              </button>
            </>
          )}
        </div>
        <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
          <button type="button" onClick={() => setZoom((z) => Math.max(50, z - 25))}>
            -
          </button>
          <span className="muted">{zoom}%</span>
          <button type="button" onClick={() => setZoom((z) => Math.min(250, z + 25))}>
            +
          </button>
        </div>
      </div>

      <div className="pdf-viewport">
        {currentUrl ? (
          <img
            src={currentUrl}
            alt={`${doc.filename} page ${safePageIdx + 1}`}
            style={{ width: `${zoom}%`, maxWidth: "none" }}
          />
        ) : (
          <div style={{ color: "#e2e8f0" }}>Page image unavailable</div>
        )}
      </div>
    </div>
  );
};

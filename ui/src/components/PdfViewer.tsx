import React, { useEffect, useRef, useState } from "react";
import { assetUrl } from "../api";
import type { CropFocusTarget, DocumentArtifact } from "../types";

interface PdfViewerProps {
  documents: DocumentArtifact[];
  focusTarget?: CropFocusTarget | null;
  onClearFocus?: () => void;
}

export const PdfViewer: React.FC<PdfViewerProps> = ({ documents, focusTarget, onClearFocus }) => {
  const [selectedDocIdx, setSelectedDocIdx] = useState(0);
  const [zoom, setZoom] = useState(100);
  const [visiblePage, setVisiblePage] = useState(1);
  const [isPanning, setIsPanning] = useState(false);

  const viewportRef = useRef<HTMLDivElement>(null);
  const pageFrameRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const panOriginRef = useRef<{ x: number; y: number; left: number; top: number } | null>(null);
  const lastScrolledNonceRef = useRef<number | null>(null);
  const scrollTargetRef = useRef<CropFocusTarget | null>(null);

  const safeDocIdx = Math.min(selectedDocIdx, Math.max(0, documents.length - 1));
  const doc = documents[safeDocIdx];
  const pages = doc?.page_image_urls ?? [];

  const scrollToFocusTarget = (target: CropFocusTarget) => {
    const vp = viewportRef.current;
    const frame = pageFrameRefs.current[target.pageIndex];
    if (!vp || !frame) return;

    const vpRect = vp.getBoundingClientRect();
    const frameRect = frame.getBoundingClientRect();
    const [x1, y1, x2, y2] = target.bbox ?? [0, 0, 1, 0.25];
    const cxRatio = (x1 + x2) / 2;
    const cyRatio = (y1 + y2) / 2;

    const targetXInVp = frameRect.left - vpRect.left + vp.scrollLeft + frameRect.width * cxRatio;
    const targetYInVp = frameRect.top - vpRect.top + vp.scrollTop + frameRect.height * cyRatio;

    vp.scrollTo({
      left: Math.max(0, targetXInVp - vp.clientWidth / 2),
      top: Math.max(0, targetYInVp - vp.clientHeight / 2),
      behavior: "smooth"
    });
    setVisiblePage(target.pageIndex + 1);
  };

  // Switch document & smoothly center viewport ONLY when focusTarget.nonce changes (#26, #61)
  useEffect(() => {
    if (!focusTarget || !documents.length) {
      scrollTargetRef.current = null;
      return;
    }
    if (lastScrolledNonceRef.current === focusTarget.nonce) return;
    lastScrolledNonceRef.current = focusTarget.nonce;
    scrollTargetRef.current = focusTarget;

    const targetDocIdx = documents.findIndex((d) => d.document_id === focusTarget.documentId);
    if (targetDocIdx >= 0 && targetDocIdx !== selectedDocIdx) {
      setSelectedDocIdx(targetDocIdx);
    }

    let r2: number | null = null;
    const r1 = requestAnimationFrame(() => {
      r2 = requestAnimationFrame(() => scrollToFocusTarget(focusTarget));
    });
    const t1 = window.setTimeout(() => scrollToFocusTarget(focusTarget), 180);
    return () => {
      cancelAnimationFrame(r1);
      if (r2 !== null) cancelAnimationFrame(r2);
      window.clearTimeout(t1);
    };
  }, [focusTarget, documents, selectedDocIdx]);

  const handleViewportScroll = () => {
    const vp = viewportRef.current;
    if (!vp || pages.length <= 1) return;
    const vpCenter = vp.getBoundingClientRect().top + vp.clientHeight * 0.35;
    let closestPage = 1;
    let bestDist = Number.POSITIVE_INFINITY;
    for (let i = 0; i < pages.length; i += 1) {
      const el = pageFrameRefs.current[i];
      if (!el) continue;
      const rect = el.getBoundingClientRect();
      const dist = Math.abs(rect.top - vpCenter);
      if (dist < bestDist) {
        bestDist = dist;
        closestPage = i + 1;
      }
    }
    setVisiblePage(closestPage);
  };

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    const vp = viewportRef.current;
    if (!vp) return;
    e.preventDefault();
    setIsPanning(true);
    panOriginRef.current = {
      x: e.clientX,
      y: e.clientY,
      left: vp.scrollLeft,
      top: vp.scrollTop
    };
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isPanning || !panOriginRef.current || !viewportRef.current) return;
    const dx = e.clientX - panOriginRef.current.x;
    const dy = e.clientY - panOriginRef.current.y;
    viewportRef.current.scrollLeft = panOriginRef.current.left - dx;
    viewportRef.current.scrollTop = panOriginRef.current.top - dy;
  };

  const stopPanning = () => {
    setIsPanning(false);
    panOriginRef.current = null;
  };

  if (!documents.length) {
    return (
      <div className="card card-alt" style={{ textAlign: "center", padding: 24 }}>
        <div style={{ fontWeight: 600 }}>No PDF pages loaded</div>
        <div className="muted">Drop a TR-13A, TR-13B, Receipt, or Vehicle Title PDF to begin.</div>
      </div>
    );
  }

  const activeHighlightMatchesDoc = focusTarget && doc && focusTarget.documentId === doc.document_id;

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%", gap: 6 }}>
      <div className="pdf-toolbar">
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          <select
            style={{ width: "auto", maxWidth: 220 }}
            value={safeDocIdx}
            onChange={(e) => {
              setSelectedDocIdx(Number(e.target.value));
              setVisiblePage(1);
              onClearFocus?.();
              viewportRef.current?.scrollTo({ top: 0, left: 0 });
            }}
          >
            {documents.map((d, i) => (
              <option key={d.document_id} value={i}>
                {d.filename} ({d.kind})
              </option>
            ))}
          </select>
          <span className="muted">
            Page {Math.min(visiblePage, Math.max(1, pages.length))} / {pages.length}
          </span>
          {activeHighlightMatchesDoc && focusTarget.bbox && (
            <button
              type="button"
              style={{
                fontSize: 10,
                padding: "2px 6px",
                background: "var(--danger-soft)",
                color: "var(--danger)",
                borderColor: "var(--danger-border)"
              }}
              onClick={() => onClearFocus?.()}
            >
              Highlight: {focusTarget.label} ×
            </button>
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
          {zoom !== 100 && (
            <button type="button" onClick={() => setZoom(100)}>
              Fit
            </button>
          )}
        </div>
      </div>

      <div
        ref={viewportRef}
        className={`pdf-viewport ${isPanning ? "panning" : ""}`}
        onScroll={handleViewportScroll}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={stopPanning}
        onMouseLeave={stopPanning}
      >
        <div className="pdf-page-stack">
          {pages.map((url, idx) => {
            const showHighlight =
              activeHighlightMatchesDoc &&
              focusTarget.bbox &&
              focusTarget.pageIndex === idx;
            const [hx1, hy1, hx2, hy2] = focusTarget?.bbox ?? [0, 0, 0, 0];
            return (
              <div key={`${doc.document_id}-p${idx}`} className="pdf-page-card">
                <div className="pdf-page-badge">
                  {doc.filename} — Page {idx + 1} of {pages.length}
                </div>
                <div
                  className="pdf-page-frame"
                  ref={(el) => {
                    pageFrameRefs.current[idx] = el;
                  }}
                >
                  <img
                    src={assetUrl(url)}
                    alt={`${doc.filename} page ${idx + 1}`}
                    draggable={false}
                    onLoad={() => {
                      const target = scrollTargetRef.current;
                      if (
                        target &&
                        doc &&
                        target.documentId === doc.document_id &&
                        target.pageIndex === idx
                      ) {
                        scrollToFocusTarget(target);
                      }
                    }}
                    style={{
                      width: `${Math.round(540 * (zoom / 100))}px`,
                      height: "auto"
                    }}
                  />
                  {showHighlight && (
                    <div
                      key={focusTarget.nonce}
                      className="pdf-highlight-box"
                      style={{
                        left: `${hx1 * 100}%`,
                        top: `${hy1 * 100}%`,
                        width: `${Math.max(1, (hx2 - hx1) * 100)}%`,
                        height: `${Math.max(1, (hy2 - hy1) * 100)}%`
                      }}
                    />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

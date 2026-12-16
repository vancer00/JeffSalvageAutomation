import React, { useEffect, useRef, useState } from "react";
import { assetUrl, copyTextToClipboard } from "../api";
import type { FieldCropMeta, ValidationFlag } from "../types";

interface CopyButtonProps {
  value: string;
  title?: string;
}

export const CopyButton: React.FC<CopyButtonProps> = ({ value, title }) => {
  const [copied, setCopied] = useState(false);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, []);

  return (
    <button
      type="button"
      title={title || "Copy to clipboard"}
      className={`copy-btn ${copied ? "copied" : ""}`}
      disabled={!value.trim()}
      onClick={() => {
        void copyTextToClipboard(value).then((ok) => {
          if (!ok) return;
          setCopied(true);
          if (timerRef.current !== null) window.clearTimeout(timerRef.current);
          timerRef.current = window.setTimeout(() => setCopied(false), 1500);
        });
      }}
    >
      {copied ? "✓ Copied" : "Copy"}
    </button>
  );
};

interface FieldWithCropProps {
  label: string;
  crop?: FieldCropMeta;
  flags?: ValidationFlag[];
  onApplySuggestion?: (value: string) => void;
  onFocusCrop?: (crop: FieldCropMeta, label: string) => void;
  badge?: React.ReactNode;
  copyValue?: string;
  children: React.ReactNode;
}

export const FieldWithCrop: React.FC<FieldWithCropProps> = ({
  label,
  crop,
  flags = [],
  onApplySuggestion,
  onFocusCrop,
  badge,
  copyValue,
  children
}) => {
  const [useEnhanced, setUseEnhanced] = useState(Boolean(crop?.enhanced_crop_url));
  const [lightboxOpen, setLightboxOpen] = useState(false);

  const unresolved = flags.filter((f) => !f.resolved);
  const hasError = unresolved.some((f) => f.severity === "error");
  const hasWarning = unresolved.some((f) => f.severity === "warning");

  const imgUrl =
    useEnhanced && crop?.enhanced_crop_url
      ? assetUrl(crop.enhanced_crop_url)
      : crop?.crop_url
        ? assetUrl(crop.crop_url)
        : "";

  const handleSnippetClick = () => {
    if (!crop) return;
    if (onFocusCrop) {
      onFocusCrop(crop, label);
    } else {
      setLightboxOpen(true);
    }
  };

  return (
    <div
      className={`field-group ${hasError ? "flagged-error" : hasWarning ? "flagged-warning" : ""}`}
    >
      <div className="field-label-row">
        <span>{label}</span>
        {(badge || copyValue !== undefined) && (
          <div className="field-label-actions">
            {badge}
            {copyValue !== undefined && <CopyButton value={copyValue} />}
          </div>
        )}
      </div>

      {children}

      {imgUrl && crop && (
        <div
          className="crop-strip clickable"
          title={onFocusCrop ? "Click to focus & highlight in main PDF viewer" : "Click to zoom"}
          onClick={handleSnippetClick}
        >
          <img src={imgUrl} alt={`${label} scan crop`} loading="lazy" />
          <div className="crop-strip-footer">
            <span className="crop-hint">
              {onFocusCrop ? "Click snippet to highlight in PDF" : "Click snippet to zoom"}
            </span>
            {crop.enhanced_crop_url && (
              <button
                type="button"
                style={{ fontSize: 10, padding: "2px 6px" }}
                onClick={(e) => {
                  e.stopPropagation();
                  setUseEnhanced((v) => !v);
                }}
              >
                {useEnhanced ? "Show Original Color" : "Show Red-Boosted"}
              </button>
            )}
          </div>
        </div>
      )}

      {unresolved.map((flag, i) => (
        <div
          key={`${flag.field}-${i}`}
          className={`flag-box ${flag.severity === "error" ? "flag-error" : "flag-warning"}`}
        >
          <span>{flag.message}</span>
          {flag.suggestions.length > 0 && onApplySuggestion && (
            <div className="repair-pills">
              {flag.suggestions.map((sug) => (
                <button
                  key={sug}
                  type="button"
                  className="repair-pill"
                  onClick={() => onApplySuggestion(sug)}
                >
                  Use {sug}
                </button>
              ))}
            </div>
          )}
        </div>
      ))}

      {lightboxOpen && imgUrl && (
        <div className="modal-backdrop" onClick={() => setLightboxOpen(false)}>
          <div className="modal" style={{ maxWidth: 680 }} onClick={(e) => e.stopPropagation()}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong>{label} — Enlarged Snippet</strong>
              <button type="button" onClick={() => setLightboxOpen(false)}>
                Close
              </button>
            </div>
            <img
              src={imgUrl}
              alt={`${label} zoomed`}
              style={{ width: "100%", border: "1px solid var(--border)", borderRadius: 4 }}
            />
          </div>
        </div>
      )}
    </div>
  );
};

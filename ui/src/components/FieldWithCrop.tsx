import React, { useState } from "react";
import { assetUrl } from "../api";
import type { FieldCropMeta, ValidationFlag } from "../types";

interface FieldWithCropProps {
  label: string;
  crop?: FieldCropMeta;
  flags?: ValidationFlag[];
  onApplySuggestion?: (value: string) => void;
  badge?: React.ReactNode;
  children: React.ReactNode;
}

export const FieldWithCrop: React.FC<FieldWithCropProps> = ({
  label,
  crop,
  flags = [],
  onApplySuggestion,
  badge,
  children
}) => {
  const [useEnhanced, setUseEnhanced] = useState(Boolean(crop?.enhanced_crop_url));
  const unresolved = flags.filter((f) => !f.resolved);
  const hasError = unresolved.some((f) => f.severity === "error");
  const hasWarning = unresolved.some((f) => f.severity === "warning");

  const imgUrl =
    useEnhanced && crop?.enhanced_crop_url
      ? assetUrl(crop.enhanced_crop_url)
      : crop?.crop_url
        ? assetUrl(crop.crop_url)
        : "";

  return (
    <div
      className={`field-group ${hasError ? "flagged-error" : hasWarning ? "flagged-warning" : ""}`}
    >
      <div className="field-label-row">
        <span>{label}</span>
        {badge}
      </div>

      {children}

      {imgUrl && (
        <div className="crop-strip">
          <img src={imgUrl} alt={`${label} scan crop`} loading="lazy" />
          {crop?.enhanced_crop_url && (
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
              <button
                type="button"
                style={{ fontSize: 10, padding: "2px 6px" }}
                onClick={() => setUseEnhanced((v) => !v)}
              >
                {useEnhanced ? "Show Original Color" : "Show Red-Boosted"}
              </button>
            </div>
          )}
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
    </div>
  );
};

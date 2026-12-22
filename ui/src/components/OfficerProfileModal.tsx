import React, { useState } from "react";
import type { DateFormat, HubConfig, OfficerProfile } from "../types";

interface OfficerProfileModalProps {
  profile: OfficerProfile;
  hubConfig: HubConfig;
  isSidePanel?: boolean;
  onOpenPortalMapping?: () => void;
  onSaveProfile: (profile: OfficerProfile) => Promise<void>;
  onSaveHubConfig: (config: HubConfig) => Promise<void>;
  onClose: () => void;
}

const DATE_FORMAT_OPTIONS: DateFormat[] = ["DD-MM-YYYY", "MM/DD/YYYY", "MM-DD-YYYY", "YYYY-MM-DD"];
const RETENTION_PRESETS: Array<{ hours: number; label: string }> = [
  { hours: 24, label: "24 hours (1 day)" },
  { hours: 48, label: "48 hours (2 days)" },
  { hours: 72, label: "72 hours (3 days)" },
  { hours: 168, label: "168 hours (7 days — Default)" }
];

export const OfficerProfileModal: React.FC<OfficerProfileModalProps> = ({
  profile,
  hubConfig,
  isSidePanel = false,
  onOpenPortalMapping,
  onSaveProfile,
  onSaveHubConfig,
  onClose
}) => {
  const [draftProfile, setDraftProfile] = useState<OfficerProfile>(profile);
  const [draftHub, setDraftHub] = useState<HubConfig>(hubConfig);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState("");

  const handleClose = () => {
    onClose();
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setSaveError("");
    try {
      await onSaveProfile(draftProfile);
      await onSaveHubConfig(draftHub);
      onClose();
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-backdrop" onClick={handleClose}>
      <form className="modal" onClick={(e) => e.stopPropagation()} onSubmit={handleSave}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <h3 style={{ margin: 0 }}>Officer Profile &amp; Settings</h3>
          <button type="button" onClick={handleClose}>
            Close
          </button>
        </div>

        {isSidePanel && onOpenPortalMapping && (
          <div
            className="card card-alt"
            style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}
          >
            <div>
              <strong>State Portal Field Mapping</strong>
              <div className="muted">Reopen point-and-click field picker or import/export JSON.</div>
            </div>
            <button
              type="button"
              onClick={() => {
                handleClose();
                onOpenPortalMapping();
              }}
            >
              Remap Fields
            </button>
          </div>
        )}

        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <strong>Officer Static Defaults (Saved Locally Across Shifts)</strong>
          <div className="row-2">
            <label>
              <div className="muted">Officer&apos;s Agency (Stage A P2)</div>
              <input
                value={draftProfile.agency}
                onChange={(e) => setDraftProfile({ ...draftProfile, agency: e.target.value })}
              />
            </label>
            <label>
              <div className="muted">Officer&apos;s Rank (Stage A P2)</div>
              <input
                value={draftProfile.rank}
                onChange={(e) => setDraftProfile({ ...draftProfile, rank: e.target.value })}
              />
            </label>
          </div>
          <div className="row-2">
            <label>
              <div className="muted">Officer Badge # (Stage B P7)</div>
              <input
                value={draftProfile.badge_number}
                onChange={(e) => setDraftProfile({ ...draftProfile, badge_number: e.target.value })}
              />
            </label>
            <label>
              <div className="muted">SVI Number (Optional)</div>
              <input
                value={draftProfile.svi_number}
                onChange={(e) => setDraftProfile({ ...draftProfile, svi_number: e.target.value })}
              />
            </label>
          </div>
          <label>
            <div className="muted">Officer Telephone # (Optional)</div>
            <input
              value={draftProfile.telephone_number}
              onChange={(e) =>
                setDraftProfile({ ...draftProfile, telephone_number: e.target.value })
              }
            />
          </label>
        </div>

        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <strong>LAN RTX 4080 Worker &amp; Wake-on-LAN</strong>
          <label>
            <div className="muted">4080 Worker LAN URL</div>
            <input
              value={draftHub.worker_url}
              onChange={(e) => setDraftHub({ ...draftHub, worker_url: e.target.value })}
            />
          </label>
          <label>
            <div className="muted">Shared Bearer Auth Token</div>
            <input
              type="password"
              value={draftHub.worker_auth_token}
              onChange={(e) => setDraftHub({ ...draftHub, worker_auth_token: e.target.value })}
            />
          </label>
          <div className="row-2">
            <label>
              <div className="muted">4080 PC MAC Address (Wake-on-LAN)</div>
              <input
                placeholder="AA:BB:CC:DD:EE:FF"
                value={draftHub.worker_mac_address}
                onChange={(e) => setDraftHub({ ...draftHub, worker_mac_address: e.target.value })}
              />
            </label>
            <label>
              <div className="muted">LAN Broadcast IP</div>
              <input
                value={draftHub.worker_broadcast_ip}
                onChange={(e) => setDraftHub({ ...draftHub, worker_broadcast_ip: e.target.value })}
              />
            </label>
          </div>
        </div>

        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <strong>Session Storage &amp; Auto-Purge Retention</strong>
          <label>
            <div className="muted">Auto-Purge Retention</div>
            <select
              value={draftHub.session_retention_hours}
              onChange={(e) =>
                setDraftHub({
                  ...draftHub,
                  session_retention_hours: Number(e.target.value)
                })
              }
            >
              {!RETENTION_PRESETS.some((p) => p.hours === draftHub.session_retention_hours) && (
                <option value={draftHub.session_retention_hours}>
                  {draftHub.session_retention_hours} hours (Custom)
                </option>
              )}
              {RETENTION_PRESETS.map((opt) => (
                <option key={opt.hours} value={opt.hours}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>
          <div className="muted">
            Keeps open Stage A cases available across days until matching TR-13B forms are uploaded.{" "}
            <strong>End Shift &amp; Purge</strong> still wipes all local files immediately.
          </div>
        </div>

        <div className="card card-alt" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <strong>Stage B Page 2 Portal Date Formats (Default: DD-MM-YYYY)</strong>
          <div className="row-3">
            {(
              [
                ["records_inspection_date", "Records Date"],
                ["physical_inspection_date", "Physical Date"],
                ["lein_ncic_check_date", "LEIN/NCIC Date"]
              ] as const
            ).map(([key, label]) => (
              <label key={key}>
                <div className="muted">{label}</div>
                <select
                  value={draftHub.date_formats[key] ?? "DD-MM-YYYY"}
                  onChange={(e) =>
                    setDraftHub({
                      ...draftHub,
                      date_formats: {
                        ...draftHub.date_formats,
                        [key]: e.target.value as DateFormat
                      }
                    })
                  }
                >
                  {DATE_FORMAT_OPTIONS.map((fmt) => (
                    <option key={fmt} value={fmt}>
                      {fmt}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
        </div>

        {saveError && <div className="flag-box flag-error">{saveError}</div>}

        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <button type="button" onClick={handleClose}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={saving}>
            {saving ? "Saving..." : "Save Settings"}
          </button>
        </div>
      </form>
    </div>
  );
};

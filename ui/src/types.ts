export type OwnershipType = "Individual" | "Business";
export type DateFormat = "DD-MM-YYYY" | "MM/DD/YYYY" | "MM-DD-YYYY" | "YYYY-MM-DD";
export type CaseStage = "stage_a" | "stage_b";
export type CaseStatus =
  | "pending"
  | "extracting"
  | "needs_review"
  | "ready"
  | "submitted"
  | "manual_fallback";
export type GpuStatus = "ready" | "waking" | "busy" | "offline" | "manual";

export interface OfficerProfile {
  agency: string;
  rank: string;
  badge_number: string;
  svi_number: string;
  telephone_number: string;
}

export interface HubConfig {
  worker_url: string;
  worker_auth_token: string;
  worker_mac_address: string;
  worker_broadcast_ip: string;
  session_retention_hours: number;
  date_formats: Record<string, DateFormat>;
}

export interface AddressData {
  street: string;
  city: string;
  state: string;
  zip_code: string;
  unit_type: string;
  unit_number: string;
  address_line_2: string;
  state_inferred: boolean;
}

export interface MechanicCertification {
  printed_name: string;
  certificate_number: string;
  expiration_date: string;
  repair_facility_number: string;
}

export interface MajorComponentPartRow {
  part_name: string;
  year: string;
  make: string;
  vin_or_id: string;
  source_and_address: string;
  date_acquired: string;
}

export interface ReceiptPartItem {
  part_name: string;
  seller: string;
  invoice_or_donor_vin: string;
  source_document_id: string;
  source_page_index?: number;
}

export interface PartsLabelingItem {
  key: string;
  label: string;
  observed_number: string;
}

export interface ValidationFlag {
  field: string;
  severity: "info" | "warning" | "error";
  message: string;
  suggestions: string[];
  resolved: boolean;
}

export interface FieldCropMeta {
  field: string;
  document_id: string;
  page_index: number;
  bbox: [number, number, number, number];
  crop_url: string;
  enhanced_crop_url: string;
}

export interface StageAData {
  owner_name: string;
  owner_first_name: string;
  owner_middle_name: string;
  owner_last_name: string;
  owner_phone: string;
  owner_phone_source: "form" | "margin" | "manual" | "missing";
  ownership_type: OwnershipType;
  ownership_confidence: number;
  form_revision: string;
  police_complaint_number: string;
  owner_address: AddressData;
  vin: string;
  mechanic_page3_vin: string;
  vin_cross_check_match: boolean | null;
  year: string;
  make: string;
  model: string;
  vehicle_color: string;
  dealer_number: string;
  failed_previous_inspection: boolean | null;
  failed_previous_inspection_date: string;
  title_number: string;
  title_state: string;
  title_state_inferred: boolean;
  mechanics: MechanicCertification[];
  selected_mechanic_index: number;
  mechanic_number: string;
  has_dln: boolean;
  dln_state: string;
  applicant_dln: string;
  mi_dln: string;
  tr13a_repairs_explanation: string;
  tr13a_part4_repairs_inspected: string;
  tr13a_major_parts: MajorComponentPartRow[];
  receipt_parts: ReceiptPartItem[];
  verified_part_keys: string[];
}

export interface ReconciliationRow {
  row_key: string;
  source: "part3_table" | "part2_narrative";
  tr13a_label: string;
  tr13a_detail: string;
  status: "matched" | "missing_receipt" | "verified_manually";
  matched_receipt: ReceiptPartItem | null;
  match_score: number;
}

export interface ReceiptReconciliation {
  rows: ReconciliationRow[];
  extra_receipt_items: ReceiptPartItem[];
  matched_count: number;
  missing_count: number;
  verified_manually_count: number;
  extra_count: number;
  no_repairs_title_expected: boolean;
}

export interface ExtractionProgress {
  active: boolean;
  step: string;
  progress: number;
}

export interface QueuedExtractionJob {
  job_id: string;
  mode: "single" | "batch";
  filenames: string[];
  file_count: number;
  status: "queued" | "extracting";
  step: string;
  progress: number;
  created_at: string;
}

export interface CropFocusTarget {
  documentId: string;
  pageIndex: number;
  bbox?: [number, number, number, number];
  label: string;
  nonce: number;
}

export interface StageBData {
  control_number: string;
  records_inspection_duration_min: number | null;
  records_inspection_date: string;
  dealer_number: string;
  physical_inspection_duration_min: number | null;
  physical_inspection_date: string;
  inspection_fee: string;
  lein_ncic_check_date: string;
  inspection_address: AddressData;
  applicant_full_name: string;
  applicant_first_name: string;
  applicant_middle_name: string;
  applicant_last_name: string;
  has_dln: boolean;
  dln_state: string;
  dln_number: string;
  public_vin_plate_missing_checked: boolean;
  has_public_vin_plate: boolean;
  missing_vin_plate_reason: string;
  public_vin: string;
  engine_number: string;
  unibody_secondary_vin: string;
  frame_secondary_vin: string;
  transmission_number: string;
  federal_cert_label_vin: string;
  requires_parts_labeling: boolean;
  parts_labeling_items: PartsLabelingItem[];
  comments: string;
  officer_badge_number: string;
  vehicle_passed: boolean | null;
  svi_number: string;
  police_complaint_number: string;
  owner_name: string;
  title_number_and_state: string;
}

export interface DocumentArtifact {
  document_id: string;
  filename: string;
  kind: string;
  page_count: number;
  page_image_urls: string[];
  uploaded_at: string;
}

export interface UnassignedReceipt {
  receipt_id: string;
  document: DocumentArtifact;
  extracted_parts: ReceiptPartItem[];
  detected_donor_vins: string[];
  seller_hint: string;
}

export interface InspectionCase {
  case_id: string;
  stage: CaseStage;
  status: CaseStatus;
  display_label: string;
  created_at: string;
  updated_at: string;
  documents: DocumentArtifact[];
  stage_a: StageAData | null;
  stage_b: StageBData | null;
  pending_receipt_parts?: ReceiptPartItem[];
  crops: Record<string, FieldCropMeta>;
  flags: ValidationFlag[];
  manual_fallback: boolean;
}

export interface FieldMappingRecipe {
  field: string;
  id?: string;
  name?: string;
  ariaLabel?: string;
  labelText?: string;
  cssPath?: string;
  tagName?: string;
  inputType?: string;
  dateFormat?: DateFormat;
  conditionalParent?: string;
}

export interface PortalPageMapping {
  pageId: string;
  anchorText?: string;
  urlFragment?: string;
  fields: Record<string, FieldMappingRecipe>;
}

export interface PortalMappings {
  origin: string;
  pages: Record<string, PortalPageMapping>;
}

export type UpdateState =
  | "idle"
  | "checking"
  | "available"
  | "downloading"
  | "verifying"
  | "applying"
  | "up_to_date"
  | "error";

export interface UpdateStatus {
  state: UpdateState;
  current_version: string;
  latest_version: string;
  notes: string;
  size_bytes: number;
  sha256: string;
  built_at: string;
  progress: number;
  message: string;
  error: string;
  supported: boolean;
  last_checked_at: string;
  just_updated_from: string;
  last_error: string;
}

export interface HubStateSnapshot {
  app_version?: string;
  update_status?: UpdateStatus;
  active_case_id: string | null;
  cases: InspectionCase[];
  unassigned_receipts: UnassignedReceipt[];
  reconciliations?: Record<string, ReceiptReconciliation>;
  extraction_queue?: QueuedExtractionJob[];
  gpu_status: GpuStatus;
  officer_profile: OfficerProfile;
  hub_config: HubConfig;
  portal_mappings: PortalMappings;
  local_token?: string;
}

import type { RichDocumentData } from '../illustratedDocument';
export type Coverage = {
  mock?: boolean;
  enumeration_complete?: boolean;
  registered?: number;
  eligible: number;
  included: number;
  waiting?: number;
  failed?: number;
  excluded?: number;
  no_content?: number;
  budget_deferred?: number;
  changed?: number;
  chunks_total?: number;
  chunks_processed?: number;
  complete: boolean;
  reason_codes?: string[];
};
export type EchoItem = {
  item_id: string;
  kind: string;
  text: string;
  subject?: { label: string; identity_basis: string };
  evidence_refs: string[];
  ignored?: boolean;
  corrected?: boolean;
  corrected_value?: string;
};
export type EchoFollowUp = {
  basis?: {
    kind: 'echo';
    day: string;
    revision: number;
    item_ids: string[];
    quote?: string;
  } | null;
  id: string;
  tracking_id: string;
  origin_day: string;
  new_day: string;
  new_revision: number;
  status: string;
  text: string;
  update_text?: string;
  original_text: string;
  evidence_refs: string[];
  created_at: number;
};
export type EchoDay = {
  has_follow_up?: boolean;
  follow_ups?: EchoFollowUp[];
  id: string;
  local_date: string;
  headline?: string;
  state: string;
  current_revision: number | null;
  read_revision: number;
  read_change_seq?: number;
  change_seq?: number;
  unread?: boolean;
  has_update?: boolean;
  dirty_at?: number | null;
  coverage: Coverage | null;
  job?: {
    state: string;
    stage?: string;
    job_id?: string;
    last_error_code?: string | null;
    progress?: { sources_processed?: number; sources_total?: number; chunks_processed?: number };
    error?: { message?: string };
  } | null;
  tracking_job?: { state: string } | null;
  body: { headline: string; overview: string; items: EchoItem[] } | null;
  updated_at?: string | number;
  next_action?: string;
};
export type EchoSettings = {
  tracking_enabled?: boolean;
  enabled: boolean;
  timezone: string;
  generate_time: string;
  enabled_from_day: string | null;
  include_suggestions: boolean;
  auto_late_days: number;
  settings_version: number;
  scope: { source_kinds: string[]; folder_ids: string[]; excluded_source_ids: string[] };
};
export type EchoSource = {
  source_type?: import('../material').SourceType;
  ref_id?: string;
  source_kind: string;
  source_id: string;
  title?: string;
  disposition?: string;
  registry_version?: number;
  excluded?: boolean;
  ingestion_day?: string;
  event_at?: number | null;
  excerpt?: string;
  document_kind?: string;
  revision?: number;
  availability?: string;
  binding?: {
    source_type?: import('../material').SourceType;
    source_kind: string;
    source_id: string;
    revision?: number;
    minutes_revision?: number;
    start_ms?: number | null;
    event_at?: number | null;
    ingestion_day?: string;
  };
  start_ms?: number | null;
  minutes_revision?: number;
};
export type ImportedDocument = {
  rich_document?: RichDocumentData;
  id: string;
  title: string;
  content: string;
  revision: number;
  ingested_at: number;
  event_at?: number | null;
  available?: boolean;
};

export type EchoCalendarDate = {
  local_date: string;
  state: string;
  current_revision: number;
  has_echo: boolean;
  unread: boolean;
  has_update: boolean;
};

export type EchoSubmission = { id: string; job_id?: string; state?: string; unchanged?: boolean };

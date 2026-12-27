import type { Recording } from './api';
export type DetailTicket = {
  id: string;
  owner: number;
  sequence: number;
  controller: AbortController;
};
export type DetailRecordRequest = { id: string; promise: Promise<Recording>; signal: AbortSignal };
export type DetailRead = {
  id: string;
  phase: 'loading' | 'ready' | 'error';
  error: string;
  request: DetailRecordRequest;
};
/** A list entry is navigation metadata, never a cached full transcript. */
export function detailShell(record: Recording): Recording {
  return {
    source_type: record.source_type,
    input_kind: record.input_kind,
    document_time: record.document_time,
    capabilities: record.capabilities,
    recording_id: record.recording_id,
    title: record.title,
    created_at: record.created_at,
    status: record.status,
    latest_result: null,
    has_audio: record.has_audio,
    audio_stored: record.audio_stored,
    ...(record.audio_url ? { has_audio: true } : {}),
    summary_status: record.summary_status,
    title_status: record.title_status,
  };
}
export class DetailRequestGate {
  private current: DetailTicket | null = null;
  private sequence = 0;
  get id() {
    return this.current?.id;
  }
  begin(id: string, owner: number) {
    this.cancel();
    return (this.current = {
      id,
      owner,
      sequence: ++this.sequence,
      controller: new AbortController(),
    });
  }
  accepts(ticket: DetailTicket, owner: number) {
    return this.current === ticket && ticket.owner === owner && !ticket.controller.signal.aborted;
  }
  cancel() {
    this.current?.controller.abort();
    this.current = null;
    this.sequence++;
  }
}

export type RecordingErrorMeta = {
  origin: 'server' | 'socket_closed' | 'socket_error' | 'send_backlog' | 'capture';
  code?: string;
  stage?: string;
  requestId?: string;
  logId?: string;
  details?: { status_code?: number; sent_samples?: number; exception_type?: string };
};

// Persist only protocol identifiers and bounded numeric diagnostics. Never copy
// arbitrary details, message bodies, URLs, credentials or transcript text.
export function recordingErrorMeta(
  origin: RecordingErrorMeta['origin'],
  value: unknown = {},
): RecordingErrorMeta {
  const source = value && typeof value === 'object' ? (value as Record<string, unknown>) : {};
  const raw =
    source.details && typeof source.details === 'object'
      ? (source.details as Record<string, unknown>)
      : {};
  const identifier = (value: unknown, max = 128) =>
    typeof value === 'string' && value.length <= max && /^[A-Za-z0-9_-]+$/.test(value)
      ? value
      : undefined;
  const integer = (value: unknown) =>
    typeof value === 'number' && Number.isSafeInteger(value) ? value : undefined;
  const samples = integer(raw.sent_samples);
  return {
    origin,
    code: identifier(source.code, 64),
    stage: identifier(source.stage || raw.local_stage, 64),
    requestId: identifier(source.request_id || raw.cloud_request_id),
    logId: identifier(source.logid || raw.cloud_logid),
    details: {
      status_code: integer(raw.status_code),
      sent_samples: samples !== undefined && samples >= 0 ? samples : undefined,
      exception_type: identifier(raw.exception_type, 64),
    },
  };
}

export class RecordingTransportError extends Error {
  constructor(
    message: string,
    readonly meta: RecordingErrorMeta,
  ) {
    super(message);
  }
}

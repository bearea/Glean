import { libraryZone } from '../libraryTime';
import { t as tr, locale as uiLocale } from '../i18n';
import RichDocument from '../RichDocument';
import type { ImportedDocument } from './echoTypes';
import { sourceLabel } from '../material';
import { useEffect, useRef, useState } from 'react';
import EchoDialog from './EchoDialog';
import StableSlot from '../StableSlot';
import { ApiError } from '../api';
import { echoApi, stateLabel } from './echoApi';
import type { EchoDay, EchoSource } from './echoTypes';
export default function EchoEvidence({
  day,
  reference,
  close,
  onError,
  onRecording,
}: {
  day: EchoDay;
  reference: string | null;
  close: () => void;
  onError: (e: unknown) => void;
  onRecording: (id: string, version?: number) => void | Promise<void>;
}) {
  const [sources, setSources] = useState<EchoSource[]>([]),
    [source, setSource] = useState<EchoSource | null>(null),
    [cursor, setCursor] = useState<string | null>(null),
    [error, setError] = useState(''),
    [loading, setLoading] = useState(true),
    [document, setDocument] = useState<ImportedDocument | null>(null),
    [page, setPage] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    setLoading(true);
    setError('');
    const read = reference
      ? echoApi.source(day, reference, abort.signal).then(setSource)
      : echoApi.sources(day, page ? cursor || undefined : undefined, abort.signal).then((value) => {
          setSources((previous) => (page ? [...previous, ...value.items] : value.items));
          setCursor(value.next_cursor);
        });
    read
      .catch((e) => {
        if (!abort.signal.aborted) {
          setError(e instanceof Error ? e.message : tr('来源暂不可用'));
          if (e instanceof ApiError && [403, 404, 410].includes(e.status)) {
            setSource(null);
            setSources([]);
            setDocument(null);
          }
          onError(e);
        }
      })
      .finally(() => {
        if (!abort.signal.aborted) setLoading(false);
      });
    return () => abort.abort();
  }, [day.id, day.current_revision, reference, page]);
  const loadMoreAnchor = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const anchor = loadMoreAnchor.current;
    if (reference || !cursor || loading || error || !anchor) return;
    let requested = false;
    const observer = new IntersectionObserver(
      (entries) => {
        if (requested || !entries.some((entry) => entry.isIntersecting)) return;
        requested = true;
        setPage((value) => value + 1);
      },
      { root: anchor.closest('.echo-dialog-body'), rootMargin: '0px 0px 80px 0px' },
    );
    observer.observe(anchor);
    return () => observer.disconnect();
  }, [reference, cursor, loading, error]);
  const binding = source?.binding || source;
  return (
    <EchoDialog sheet title={reference ? tr('来源依据') : tr('覆盖范围')} close={close}>
      {reference && (loading || error) && (
        <StableSlot
          height={56}
          loading={loading}
          error={error}
          retry={() => setPage((v) => v + 1)}
        />
      )}
      {!reference && (
        <>
          <p>
            {tr('按收录日')} {day.local_date}{' '}
            {tr('· {0}。收录日期不代表事件发生日期。', libraryZone)}
          </p>
          <p>
            {day.coverage?.enumeration_complete === false
              ? tr('正在统计，当前页不作为资料总数')
              : tr(
                  '已纳入 {0} / {1} 份可用资料',
                  day.coverage?.included ?? '—',
                  day.coverage?.eligible ?? '—',
                )}
          </p>
          <div className="echo-evidence-results" aria-busy={loading || undefined}>
            {sources.map((s, i) => (
              <div className="echo-source-row" key={s.source_kind + s.source_id + i}>
                <strong>{s.title || tr('资料')}</strong>
                <span>
                  {s.source_kind === 'document' ? tr('文稿') : sourceLabel(s.source_type)} ·{' '}
                  {stateLabel(s.disposition || 'waiting')}
                </span>
                <small>
                  {tr('收录')} {s.ingestion_day || tr('未知')} {tr('· 发生日期')}{' '}
                  {s.event_at
                    ? new Date(s.event_at * 1000).toLocaleDateString(uiLocale, {
                        timeZone: libraryZone,
                      })
                    : tr('未知')}
                </small>
              </div>
            ))}
            {(loading || error) && (
              <StableSlot
                height={56}
                loading={loading}
                error={error}
                retry={() => setPage((v) => v + 1)}
              />
            )}
            {!loading && !error && !sources.length && (
              <p className="echo-fine">{tr('当前没有可显示的范围资料。')}</p>
            )}
          </div>
          <div ref={loadMoreAnchor} aria-hidden="true" style={{ height: 1 }} />
          <p className="echo-fine">
            {tr('纪要覆盖与原文核对是不同范围；只有实际完成的来源计入已纳入。')}
          </p>
        </>
      )}
      {source && (
        <>
          <p>
            {source.title || tr('引用依据')} ·{' '}
            {source.document_kind === 'minutes' ? tr('纪要转述') : tr('原文依据')}{' '}
            {tr('· 固定版本')} {source.revision || day.current_revision}
          </p>
          <blockquote>{source.excerpt || tr('当前没有可显示的引用片段')}</blockquote>
          <p className="echo-fine">
            {binding?.start_ms != null
              ? tr(
                  '定位 {0}:{1}',
                  Math.floor(binding.start_ms / 60000),
                  String(Math.floor(binding.start_ms / 1000) % 60).padStart(2, '0'),
                )
              : tr('引用按文字内容定位，不推测音频时间。')}
          </p>
          <button
            className="text-button"
            disabled={source.availability === 'revoked' || !!error}
            onClick={async () => {
              if (!binding) return;
              if (binding.source_kind === 'recording') {
                try {
                  await onRecording(
                    binding.source_id,
                    binding.minutes_revision || binding.revision,
                  );
                  close();
                } catch (e) {
                  setError(e instanceof Error ? e.message : tr('暂时不能打开来源'));
                }
              } else {
                setLoading(true);
                echoApi
                  .document(binding.source_id)
                  .then(setDocument)
                  .catch((e) => {
                    setError(e instanceof Error ? e.message : tr('文稿不可用'));
                    if (e instanceof ApiError && [403, 404, 410].includes(e.status)) {
                      setSource(null);
                      setDocument(null);
                    }
                    onError(e);
                  })
                  .finally(() => setLoading(false));
              }
            }}
          >
            {tr('打开完整资料')}
          </button>
          {document && (
            <article className="echo-document">
              <h3>{document.title}</h3>
              {document.rich_document ? (
                <RichDocument initial={document.rich_document} onError={onError} />
              ) : (
                <p>{document.content}</p>
              )}
            </article>
          )}
        </>
      )}
    </EchoDialog>
  );
}

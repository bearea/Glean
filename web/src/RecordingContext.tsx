import { t as tr } from './i18n';
import type { DetailRecordRequest } from './detailNavigation';
import SpeakerPicker from './SpeakerPicker';
import { voiceprints } from './voiceprints';
import { speakerChoices } from './speakerChoices';
import { normalizeSpeakerName, resolveSpeakerName, visibleSpeakerName } from './speakerNames';
import {
  createContext,
  useContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import type { ReactNode } from 'react';
import { Calendar, Pencil, X, LoaderCircle, RotateCcw } from 'lucide-react';
import { ApiError, request } from './api';
import { errorMessage } from './session';
import './RecordingContext.css';
import { supportedZone } from './libraryTime';
import { backgroundTimeLabel, zonedInput, parseZonedInput } from './recordingTime';
import type { RecordingBackground } from './recordingTime';
import { infoTime } from './reportInfoTime';
import type { ReportDisplayTime } from './reportInfoTime';
import { generationView, acceptIntelligence, generationPollDelay } from './generationState';
import type { Intelligence, GenerationKind } from './generationState';
import { reportUpdateState } from './reportUpdateState';
export type Speaker = {
  speaker_id: string;
  display_name: string;
  custom_name?: string | null;
  utterance_count?: number;
  default_display_name?: string | null;
  can_restore_original?: boolean;
  vendor_speaker_id?: string | null;
};
export type EffectiveUtterance = {
  utterance_id: string;
  utterance_index: number;
  vendor_speaker_id: string | null;
  speaker_id: string | null;
  display_name: string;
  start_ms: number | null;
  end_ms: number | null;
  text: string;
};
export type SpeakerData = {
  recording_id: string;
  mapping_revision: number;
  assignment_revision?: number;
  speakers: Speaker[];
  participants?: Speaker[];
  utterances?: EffectiveUtterance[];
};
export type ContextMetadata = {
  minutes_update_required?: boolean;
  minutes_update_reason?: string | null;
  mapping_revision?: number;
  summary_speaker_mapping_revision?: number;
  recording_context?: RecordingBackground;
};
type Value = {
  textSource: boolean;
  intelligence: Intelligence | null;
  generationError: string;
  requesting: GenerationKind | 'report' | null;
  updateReport: () => Promise<void>;
  regenerate: (kind: GenerationKind) => Promise<void>;
  data: SpeakerData | null;
  metadata: ContextMetadata | null;
  background: RecordingBackground | null;
  editDate: () => void;
  dateEditable: boolean;
  busy: boolean;
  editable: boolean;
  refresh: () => Promise<void>;
  edit: (speakerId: string, utteranceId?: string, initialMode?: 'one') => void;
  version: number;
};
const SpeakerContext = createContext<Pick<Value, 'data' | 'edit' | 'editable' | 'busy'>>({
  data: null,
  edit: () => {},
  editable: false,
  busy: false,
});
const speakerIndexes = new WeakMap<
  SpeakerData,
  { turns: Map<number, EffectiveUtterance>; people: Map<string, number> }
>();
function indexSpeakers(data: SpeakerData) {
  let index = speakerIndexes.get(data);
  if (!index) {
    index = {
      turns: new Map(data.utterances?.map((turn) => [turn.utterance_index, turn])),
      people: new Map(data.speakers.map((person, i) => [person.speaker_id, i])),
    };
    speakerIndexes.set(data, index);
  }
  return index;
}
const Context = createContext<Value>({
  textSource: false,
  intelligence: null,
  generationError: '',
  requesting: null,
  updateReport: async () => {},
  regenerate: async () => {},
  data: null,
  metadata: null,
  background: null,
  editDate: () => {},
  dateEditable: false,
  busy: false,
  editable: false,
  refresh: async () => {},
  edit: () => {},
  version: 0,
});
export const useRecordingContext = () => useContext(Context);
export const useTranscriptSpeakerContext = () => useContext(SpeakerContext);
export function RecordingContextProvider({
  id,
  editable,
  allowDateEdit,
  children,
  onError,
  recordRequest,
  textSource = false,
}: {
  textSource?: boolean;
  recordRequest?: DetailRecordRequest;
  id?: string;
  editable: boolean;
  allowDateEdit: boolean;
  children: ReactNode;
  onError: (e: unknown) => void;
}) {
  const [intelligenceState, setIntelligenceState] = useState<{
      id: string;
      data: Intelligence;
    } | null>(null),
    [generationError, setGenerationError] = useState(''),
    [requesting, setRequesting] = useState<GenerationKind | 'report' | null>(null);
  const generationReads = useRef(0),
    generationLock = useRef(false),
    generationTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined),
    readGeneration = useRef<() => Promise<void>>(async () => {}),
    generationKey = useRef(''),
    latestIntelligence = useRef<Intelligence | null>(null),
    latestIntelligenceKey = useRef('');
  const [state, setState] = useState<{
      id: string;
      data: SpeakerData;
      metadata: ContextMetadata;
      background: RecordingBackground | null;
    } | null>(null),
    [dateEditing, setDateEditing] = useState(false),
    [editing, setEditing] = useState<{
      speakerId: string;
      utteranceId?: string;
      initialMode?: 'one';
    } | null>(null),
    [busy, setBusy] = useState(false),
    [version, setVersion] = useState(0),
    [error, setError] = useState('');
  const reads = useRef(0),
    saving = useRef(false);
  const metadataAbort = useRef<AbortController | null>(null),
    generationAbort = useRef<AbortController | null>(null);
  const sharedRecord = useRef(recordRequest),
    consumedRecord = useRef<DetailRecordRequest | undefined>(undefined),
    readingRecord = useRef<DetailRecordRequest | undefined>(undefined);
  sharedRecord.current = recordRequest;
  const epoch = useRef(0),
    currentId = useRef(id),
    errors = useRef(onError);
  currentId.current = id;
  errors.current = onError;
  function applyIntelligence(value: Intelligence, rid: string) {
    if (!acceptIntelligence(latestIntelligence.current, value)) {
      clearTimeout(generationTimer.current);
      generationTimer.current = setTimeout(() => void readGeneration.current(), 1000);
      return;
    }
    const snapshotKey = JSON.stringify(value);
    if (latestIntelligenceKey.current !== snapshotKey) {
      latestIntelligenceKey.current = snapshotKey;
      latestIntelligence.current = value;
      setIntelligenceState({ id: rid, data: value });
    }
    const key = JSON.stringify([
      value.summary_status,
      value.title_status,
      value.minutes_version,
      value.summary_operation_id,
      value.title_operation_id,
      value.ai_state_revision,
    ]);
    if (generationKey.current !== key) {
      generationKey.current = key;
      setVersion((v) => v + 1);
    }
    clearTimeout(generationTimer.current);
    generationTimer.current = setTimeout(
      () => void readGeneration.current(),
      generationPollDelay(value),
    );
  }
  async function refreshIntelligence() {
    if (!id || !allowDateEdit) return;
    generationAbort.current?.abort();
    const controller = (generationAbort.current = new AbortController());
    const rid = id,
      generation = epoch.current,
      sequence = ++generationReads.current;
    try {
      const value = await request<Intelligence>(
        `/api/asr/recordings/${encodeURIComponent(rid)}/summary`,
        { signal: controller.signal },
      );
      if (
        controller.signal.aborted ||
        generation !== epoch.current ||
        currentId.current !== rid ||
        sequence !== generationReads.current
      )
        return;
      applyIntelligence(value, rid);
      setGenerationError('');
    } catch (e) {
      if (
        controller.signal.aborted ||
        generation !== epoch.current ||
        currentId.current !== rid ||
        sequence !== generationReads.current
      )
        return;
      if (e instanceof ApiError && e.status === 401) errors.current(e);
      else if (!(e instanceof ApiError && e.status === 404)) {
        setGenerationError(errorMessage(e));
        generationTimer.current = setTimeout(() => void readGeneration.current(), 4000);
      }
    }
  }
  readGeneration.current = refreshIntelligence;
  async function regenerate(kind: GenerationKind) {
    if (!id || generationLock.current || generationView(latestIntelligence.current, kind).running)
      return;
    const rid = id,
      generation = epoch.current;
    generationLock.current = true;
    generationReads.current++;
    clearTimeout(generationTimer.current);
    setRequesting(kind);
    setGenerationError('');
    try {
      const value = await request<Intelligence>(
        `/api/asr/recordings/${encodeURIComponent(rid)}/${kind}?regenerate=true`,
        { method: 'POST' },
      );
      if (generation !== epoch.current || currentId.current !== rid) return;
      generationReads.current++;
      if (value.summary_status) applyIntelligence(value, rid);
      else await refreshIntelligence();
    } catch (e) {
      if (generation !== epoch.current || currentId.current !== rid) return;
      setGenerationError(errorMessage(e));
      if (e instanceof ApiError && e.status === 401) errors.current(e);
      else generationTimer.current = setTimeout(() => void readGeneration.current(), 1200);
    } finally {
      if (generation === epoch.current && currentId.current === rid) {
        generationLock.current = false;
        setRequesting(null);
      }
    }
  }
  async function updateReport() {
    if (!id || generationLock.current || reportUpdateState(latestIntelligence.current).running)
      return;
    const rid = id,
      generation = epoch.current;
    generationLock.current = true;
    generationReads.current++;
    clearTimeout(generationTimer.current);
    setRequesting('report');
    setGenerationError('');
    try {
      const value = await request<Intelligence>(
        `/api/asr/recordings/${encodeURIComponent(rid)}/update-all`,
        { method: 'POST' },
      );
      if (generation !== epoch.current || currentId.current !== rid) return;
      generationReads.current++;
      applyIntelligence(value, rid);
    } catch (e) {
      if (generation !== epoch.current || currentId.current !== rid) return;
      setGenerationError(errorMessage(e));
      if (e instanceof ApiError && e.status === 401) errors.current(e);
      else generationTimer.current = setTimeout(() => void readGeneration.current(), 1200);
    } finally {
      if (generation === epoch.current && currentId.current === rid) {
        generationLock.current = false;
        setRequesting(null);
      }
    }
  }
  async function refresh() {
    if (!id) return;
    metadataAbort.current?.abort();
    const controller = (metadataAbort.current = new AbortController());
    const generation = epoch.current,
      rid = id,
      sequence = ++reads.current;
    // This promise is the full detail GET, never the list navigation shell. Reuse it
    // once; later edits and independent refreshes must read fresh server metadata.
    const shared = sharedRecord.current;
    readingRecord.current = shared;
    const metadataPromise =
      shared?.id === rid && shared !== consumedRecord.current
        ? shared.promise.then((full) => {
            if (
              !controller.signal.aborted &&
              generation === epoch.current &&
              currentId.current === rid
            )
              consumedRecord.current = shared;
            return full as unknown as ContextMetadata;
          })
        : request<ContextMetadata>(`/api/asr/recordings/${encodeURIComponent(rid)}`, {
            signal: controller.signal,
          });
    void refreshIntelligence();
    try {
      const [data, metadata, background] = await Promise.all([
        request<SpeakerData>(`/api/asr/recordings/${encodeURIComponent(rid)}/speakers`, {
          signal: controller.signal,
        }),
        metadataPromise,
        request<RecordingBackground>(`/api/asr/recordings/${encodeURIComponent(rid)}/context`, {
          signal: controller.signal,
        }).catch((e) => {
          if (e instanceof ApiError && e.status === 404) return null;
          throw e;
        }),
      ]);
      if (
        !controller.signal.aborted &&
        generation === epoch.current &&
        currentId.current === rid &&
        sequence === reads.current
      ) {
        setState({ id: rid, data, metadata, background });
        setVersion((v) => v + 1);
      }
    } catch (e) {
      if (
        !controller.signal.aborted &&
        generation === epoch.current &&
        currentId.current === rid &&
        sequence === reads.current
      ) {
        if (e instanceof ApiError && e.status === 401) errors.current(e);
        else if (!(e instanceof ApiError && e.status === 404)) setError(errorMessage(e));
      }
    }
  }
  useEffect(() => {
    if (consumedRecord.current?.id !== id) consumedRecord.current = undefined;
    if (readingRecord.current?.id !== id) readingRecord.current = undefined;
    epoch.current++;
    reads.current++;
    generationReads.current++;
    generationLock.current = false;
    clearTimeout(generationTimer.current);
    setIntelligenceState(null);
    setGenerationError('');
    setRequesting(null);
    generationKey.current = '';
    latestIntelligence.current = null;
    latestIntelligenceKey.current = '';
    saving.current = false;
    setState(null);
    setDateEditing(false);
    setEditing(null);
    setBusy(false);
    setError('');
    if (id) void refresh();
    return () => {
      epoch.current++;
      generationReads.current++;
      clearTimeout(generationTimer.current);
      metadataAbort.current?.abort();
      generationAbort.current?.abort();
    };
  }, [id, allowDateEdit]);
  useEffect(() => {
    if (!id || !recordRequest || recordRequest.id !== id) return;
    const abort = () => {
      metadataAbort.current?.abort();
      generationAbort.current?.abort();
    };
    recordRequest.signal.addEventListener('abort', abort, { once: true });
    if (recordRequest !== readingRecord.current) void refresh();
    return () => recordRequest.signal.removeEventListener('abort', abort);
  }, [id, recordRequest]);
  useEffect(() => {
    const resume = () => {
      if (document.visibilityState === 'visible') void readGeneration.current();
    };
    window.addEventListener('focus', resume);
    window.addEventListener('pageshow', resume);
    document.addEventListener('visibilitychange', resume);
    return () => {
      window.removeEventListener('focus', resume);
      window.removeEventListener('pageshow', resume);
      document.removeEventListener('visibilitychange', resume);
    };
  }, []);
  const data = state && state.id === id ? state.data : null,
    metadata = state && state.id === id ? state.metadata : null,
    background = state && state.id === id ? state.background : null;
  useEffect(() => {
    const changed = (event: Event) => {
      if ((event as CustomEvent).detail === id) void refresh();
    };
    window.addEventListener('glean:document-changed', changed);
    return () => window.removeEventListener('glean:document-changed', changed);
  }, [id]);
  async function save(path: string, body: Record<string, unknown>) {
    if (!id || !data || saving.current) return;
    saving.current = true;
    reads.current++;
    generationReads.current++;
    const generation = epoch.current,
      rid = id;
    setBusy(true);
    setError('');
    try {
      const value = await request<SpeakerData & ContextMetadata>(
        `/api/asr/recordings/${encodeURIComponent(rid)}/${path}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            ...body,
            ...(path === 'context'
              ? { expected_context_metadata_revision: background?.context_metadata_revision }
              : { expected_mapping_revision: data.mapping_revision }),
          }),
        },
      );
      if (generation !== epoch.current || currentId.current !== rid) return;
      reads.current++;
      setState((previous) =>
        previous?.id === rid
          ? {
              ...previous,
              ...(path === 'context'
                ? { metadata: value, background: value.recording_context ?? previous.background }
                : { data: value, metadata: { ...previous.metadata, ...value } }),
            }
          : previous,
      );
      setEditing(null);
      setDateEditing(false);
      await refresh();
    } catch (e) {
      if (generation === epoch.current && currentId.current === rid) {
        if (e instanceof ApiError && e.status === 401) errors.current(e);
        setError(
          e instanceof ApiError && e.code === 'original_speaker_unavailable'
            ? tr('此处没有可恢复的原始说话人。')
            : e instanceof ApiError && e.code === 'speaker_name_ambiguous'
              ? tr('存在同名说话人，请在列表中明确选择一位。')
              : e instanceof ApiError &&
                  ['speaker_mapping_conflict', 'recording_context_conflict'].includes(e.code || '')
                ? tr('标注已在其他窗口更新，请核对最新信息后再保存。')
                : errorMessage(e),
        );
        if (
          e instanceof ApiError &&
          ['speaker_mapping_conflict', 'recording_context_conflict'].includes(e.code || '')
        )
          await refresh();
      }
    } finally {
      if (generation === epoch.current && currentId.current === rid) {
        saving.current = false;
        setBusy(false);
      }
    }
  }
  const intelligence =
    intelligenceState && intelligenceState.id === id ? intelligenceState.data : null;
  // Meter updates in App must not broadcast an unchanged recording context to every
  // speaker label. Actions capture only the semantic state listed here; async
  // ownership and latest generation/error handlers continue to use their refs.
  const editSpeaker = useCallback(
    (speakerId: string, utteranceId?: string, initialMode?: 'one') => {
      setError('');
      setEditing({ speakerId, utteranceId, initialMode });
    },
    [],
  );
  const contextValue = useMemo<Value>(
    () => ({
      textSource,
      intelligence,
      generationError,
      requesting,
      updateReport,
      regenerate,
      data,
      metadata,
      background,
      editDate: () => {
        setError('');
        setDateEditing(true);
      },
      dateEditable: allowDateEdit && !!background,
      busy,
      editable: editable && !textSource && !!data,
      refresh,
      version,
      edit: editSpeaker,
    }),
    [
      id,
      textSource,
      editable,
      allowDateEdit,
      intelligence,
      generationError,
      requesting,
      data,
      metadata,
      background,
      busy,
      version,
      editSpeaker,
    ],
  );
  const speakerValue = useMemo(
    () => ({ data, edit: editSpeaker, editable: contextValue.editable, busy }),
    [data, editSpeaker, contextValue.editable, busy],
  );
  return (
    <Context.Provider value={contextValue}>
      <SpeakerContext.Provider value={speakerValue}>{children}</SpeakerContext.Provider>
      {dateEditing && background && (
        <DateEditor
          background={background}
          busy={busy}
          error={error}
          close={() => setDateEditing(false)}
          save={(body) => save('context', body)}
        />
      )}{' '}
      {editing && data && (
        <SpeakerEditor
          key={editing.speakerId + ':' + editing.utteranceId}
          speakerId={editing.speakerId}
          utteranceId={editing.utteranceId}
          initialMode={editing.initialMode}
          data={data}
          busy={busy}
          error={error}
          close={() => setEditing(null)}
          save={save}
        />
      )}
    </Context.Provider>
  );
}
function SpeakerEditor({
  speakerId,
  utteranceId,
  initialMode,
  data,
  busy,
  error,
  close,
  save,
}: {
  speakerId: string;
  utteranceId?: string;
  initialMode?: 'one';
  data: SpeakerData;
  busy: boolean;
  error: string;
  close: () => void;
  save: (path: string, body: Record<string, unknown>) => Promise<void>;
}) {
  const speakerIndex = data.speakers.findIndex((item) => item.speaker_id === speakerId),
    speaker = data.speakers[speakerIndex],
    initialName = speaker ? visibleSpeakerName(speaker, speakerIndex) : tr('说话人未提供');
  const [mode, setMode] = useState<'all' | 'one'>(
      speakerId === '__unknown' || initialMode === 'one' ? 'one' : 'all',
    ),
    [action, setAction] = useState<'text' | 'existing'>('existing'),
    [drafts, setDrafts] = useState({ all: speaker ? initialName : '', one: '' }),
    [choices, setChoices] = useState<{ all?: string; one?: string }>({
      all: speaker?.speaker_id,
      one: speaker?.speaker_id,
    }),
    [composing, setComposing] = useState(false),
    [restoring, setRestoring] = useState(false),
    pane = useRef<HTMLDivElement>(null),
    changeIds = useRef(new Map<string, string>());
  const [library, setLibrary] = useState<Awaited<ReturnType<typeof voiceprints.list>>['items']>([]),
    [libraryError, setLibraryError] = useState(''),
    [libraryRetry, setLibraryRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLibraryError('');
    voiceprints
      .list(controller.signal)
      .then((value) => {
        if (!controller.signal.aborted) setLibrary(value.items);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLibraryError(tr('声纹库读取失败'));
      });
    return () => controller.abort();
  }, [libraryRetry]);
  const options = useMemo(() => speakerChoices(data.speakers, library), [data.speakers, library]),
    chosen = options.find((person) => person.speaker_id === choices[mode]);
  const blurInput = () => {
    if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
    setComposing(false);
  };
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    pane.current?.querySelector<HTMLElement>('button')?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (
        event.key === 'Escape' &&
        !busy &&
        !event.isComposing &&
        !document.querySelector('.speaker-choice-options')
      ) {
        event.stopImmediatePropagation();
        close();
      }
      if (event.key === 'Tab' && !document.querySelector('.speaker-choice-options')) {
        const controls = Array.from(
            pane.current?.querySelectorAll<HTMLElement>(
              'button:not(:disabled),input:not(:disabled)',
            ) || [],
          ).filter((el) => el.getClientRects().length),
          first = controls[0],
          last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus({ preventScroll: true });
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus({ preventScroll: true });
        }
      }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      previous?.focus({ preventScroll: true });
    };
  }, [busy]);
  const originalTurn = data.utterances?.find((turn) => turn.utterance_id === utteranceId),
    vendorPerson = data.speakers.find(
      (person) => person.speaker_id === originalTurn?.vendor_speaker_id,
    ),
    restoreName =
      mode === 'one'
        ? vendorPerson
          ? visibleSpeakerName(vendorPerson, data.speakers.indexOf(vendorPerson))
          : tr('原始说话人')
        : speaker?.default_display_name
          ? visibleSpeakerName(
              { ...speaker, display_name: speaker.default_display_name },
              speakerIndex,
            )
          : tr('原始说话人');
  const restoreAvailable =
    mode === 'all'
      ? !!speaker &&
        (speaker.can_restore_original ??
          (speaker.vendor_speaker_id !== null && !speaker.speaker_id.startsWith('local_')))
      : originalTurn?.vendor_speaker_id != null;
  const result = resolveSpeakerName(drafts[mode], data.speakers),
    ambiguous = action === 'text' && mode === 'one' && result.ambiguous,
    valid = restoring || (action === 'existing' ? !!chosen : result.valid && !ambiguous),
    assignment = mode === 'one' || (!restoring && action === 'existing');
  function submit() {
    if (!valid || busy || composing) return;
    if (restoring) {
      void save(
        mode === 'all'
          ? `speakers/${encodeURIComponent(speakerId)}/assignment`
          : `utterances/${encodeURIComponent(utteranceId!)}/speaker`,
        mode === 'all' ? { restore: true } : { speaker_id: null },
      );
      return;
    }
    if (action === 'existing' && chosen?.libraryName) {
      const name = chosen.libraryName;
      if (mode === 'all') {
        void save(`speakers/${encodeURIComponent(speakerId)}`, { display_name: name });
        return;
      }
      let changeId = changeIds.current.get(name);
      if (!changeId) {
        changeId = crypto.randomUUID();
        changeIds.current.set(name, changeId);
      }
      void save(`utterances/${encodeURIComponent(utteranceId!)}/speaker`, {
        new_display_name: name,
        client_change_id: changeId,
      });
      return;
    }
    if (action === 'existing') {
      void save(
        mode === 'all'
          ? `speakers/${encodeURIComponent(speakerId)}/assignment`
          : `utterances/${encodeURIComponent(utteranceId!)}/speaker`,
        { speaker_id: choices[mode] },
      );
      return;
    }
    if (mode === 'all') {
      void save(`speakers/${encodeURIComponent(speakerId)}`, {
        display_name:
          result.name === normalizeSpeakerName(initialName)
            ? (speaker?.custom_name ?? null)
            : result.name,
      });
      return;
    }
    let changeId = changeIds.current.get(result.name);
    if (!changeId) {
      changeId = crypto.randomUUID();
      changeIds.current.set(result.name, changeId);
    }
    void save(`utterances/${encodeURIComponent(utteranceId!)}/speaker`, {
      new_display_name: result.name,
      client_change_id: changeId,
    });
  }
  return (
    <div className="native-dialog-backdrop">
      <div
        className="speaker-editor speaker-separated-editor native-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={tr('编辑说话人')}
        ref={pane}
      >
        <header>
          <h3>{tr('编辑说话人')}</h3>
          <button
            className="icon"
            aria-label={tr('关闭说话人编辑')}
            disabled={busy}
            onClick={close}
          >
            <X size={20} />
          </button>
        </header>
        <div
          className="native-segment speaker-range-tabs"
          role="tablist"
          aria-label={tr('应用范围')}
        >
          <button
            role="tab"
            aria-selected={mode === 'all'}
            disabled={busy || speakerId === '__unknown' || !speaker}
            onClick={(event) => {
              blurInput();
              setMode('all');
              setRestoring(false);
              event.currentTarget.focus({ preventScroll: true });
            }}
          >
            {tr('全部同身份发言')}
          </button>
          <button
            role="tab"
            aria-selected={mode === 'one'}
            disabled={busy || !utteranceId}
            onClick={(event) => {
              blurInput();
              setMode('one');
              setAction('existing');
              setRestoring(false);
              event.currentTarget.focus({ preventScroll: true });
            }}
          >
            {tr('仅这一段')}
          </button>
        </div>
        <div
          className="native-segment speaker-action-tabs"
          role="tablist"
          aria-label={tr('操作方式')}
        >
          <button
            role="tab"
            aria-selected={action === 'existing'}
            disabled={busy}
            onClick={(event) => {
              blurInput();
              setAction('existing');
              setRestoring(false);
              event.currentTarget.focus({ preventScroll: true });
            }}
          >
            {tr('选择已有')}
          </button>
          <button
            role="tab"
            aria-selected={action === 'text'}
            disabled={busy}
            onClick={(event) => {
              blurInput();
              setAction('text');
              setRestoring(false);
              event.currentTarget.focus({ preventScroll: true });
            }}
          >
            {mode === 'all' ? tr('修改姓名') : tr('新建说话人')}
          </button>
        </div>
        <div className="speaker-edit-fields">
          <p className="speaker-current-name" title={initialName}>
            {tr('当前：')}
            {initialName}
          </p>
          <label
            className="speaker-action-label"
            htmlFor={action === 'text' ? 'speaker-name-text' : undefined}
          >
            {action === 'text' ? tr('姓名') : tr('已有说话人')}
          </label>
          <div className="speaker-action-field">
            {action === 'text' ? (
              <input
                id="speaker-name-text"
                aria-label={tr('说话人姓名')}
                value={restoring ? restoreName : drafts[mode]}
                autoComplete="off"
                maxLength={64}
                disabled={busy}
                placeholder={mode === 'all' ? tr('输入修改后的姓名') : tr('输入新说话人姓名')}
                onChange={(event) => {
                  setRestoring(false);
                  setDrafts((previous) => ({ ...previous, [mode]: event.target.value }));
                }}
                onCompositionStart={() => setComposing(true)}
                onCompositionEnd={() => setComposing(false)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' && !event.nativeEvent.isComposing)
                    event.preventDefault();
                }}
              />
            ) : (
              <SpeakerPicker
                key={mode}
                people={options}
                value={choices[mode]}
                displayOverride={restoring ? restoreName : undefined}
                disabled={busy}
                onChange={(id) => {
                  setRestoring(false);
                  setChoices((previous) => ({ ...previous, [mode]: id }));
                }}
              />
            )}
            <button
              className="speaker-restore-action"
              type="button"
              aria-label={tr('恢复原始说话人')}
              title={
                restoreAvailable
                  ? tr('恢复原始说话人，保存后生效')
                  : tr('此处没有可恢复的原始说话人')
              }
              aria-pressed={restoring}
              disabled={busy || !restoreAvailable}
              onClick={() => {
                blurInput();
                setRestoring(true);
              }}
            >
              <RotateCcw size={16} aria-hidden="true" />
            </button>
          </div>
          <p className="speaker-restore-note">
            {libraryError ? (
              <>
                <span>{libraryError} · </span>
                <button
                  type="button"
                  className="text-button"
                  disabled={busy}
                  onClick={() => setLibraryRetry((n) => n + 1)}
                >
                  {tr('重试')}
                </button>
              </>
            ) : (
              tr('恢复后需保存才生效')
            )}
          </p>
          <p className="speaker-operation-note">
            {mode === 'all'
              ? action === 'text'
                ? tr('只修改当前身份的姓名，不新建身份；已单独分出的段落保留。')
                : tr('将当前同身份发言分给所选的人；已单独分出的段落保留。')
              : action === 'text'
                ? tr('为此段填写姓名；若已唯一存在则复用，重名时请明确选择。')
                : tr('只调整此段归属，原始文字、时间和其他段落保留。')}
          </p>
          <div className="speaker-edit-error" role="status">
            {error ||
              (restoring
                ? tr('将恢复原始说话人，取消不会修改。')
                : ambiguous
                  ? tr('有多个同名说话人，请切换“选择已有”明确选一位')
                  : action === 'text' && drafts[mode] && !result.valid
                    ? tr('姓名最多32字，不能含控制符或尖括号')
                    : '\u00a0')}
          </div>
        </div>
        <footer>
          <button disabled={busy} onClick={close}>
            {tr('取消')}
          </button>
          <button disabled={busy || !valid || composing} onClick={submit}>
            {busy ? tr('正在保存') : assignment ? tr('保存归属') : tr('保存姓名')}
          </button>
        </footer>
      </div>
    </div>
  );
}
export function SpeakerLabel({
  vendorId,
  index,
  live = false,
}: {
  vendorId: string | null;
  index: number;
  live?: boolean;
}) {
  const context = useContext(SpeakerContext),
    lookup = context.data ? indexSpeakers(context.data) : null,
    utterance = live ? undefined : lookup?.turns.get(index),
    id = utterance ? utterance.speaker_id : vendorId == null ? null : String(vendorId),
    personIndex = id === null ? -1 : (lookup?.people.get(id) ?? -1),
    person = personIndex >= 0 ? context.data?.speakers[personIndex] : undefined,
    name =
      id === null
        ? tr('说话人未提供')
        : visibleSpeakerName(
            { speaker_id: id, display_name: utterance?.display_name || person?.display_name || '' },
            live && personIndex < 0 && /^\d{1,3}$/.test(id) ? Number(id) : Math.max(0, personIndex),
          );
  const editable = (id !== null || !!utterance?.utterance_id) && context.editable;
  const content = (
    <>
      <span className={`speaker-avatar speaker-${index % 3}`} aria-hidden="true">
        {id === null ? '?' : name.slice(0, 1)}
      </span>
      <strong className="effective-speaker-name">{name}</strong>
    </>
  );
  return editable ? (
    <button
      className="speaker-identity speaker-identity-button"
      aria-label={tr('编辑第{0}段说话人', index + 1)}
      aria-description={tr('当前说话人：{0}', name)}
      aria-haspopup="dialog"
      title={tr('编辑说话人：{0}', name)}
      disabled={context.busy}
      onClick={() => context.edit(id ?? '__unknown', utterance?.utterance_id)}
    >
      {content}
    </button>
  ) : (
    <span className="speaker-identity" title={name}>
      {content}
    </span>
  );
}

export function EffectiveParticipants() {
  const context = useRecordingContext();
  return (
    <div className="context-participants" aria-label={tr('有效参会人')}>
      {context.data?.participants?.map((person, index) => (
        <button
          key={person.speaker_id}
          disabled={!context.editable || context.busy}
          title={visibleSpeakerName(person, index)}
          onClick={() => context.edit(person.speaker_id)}
        >
          <span>{visibleSpeakerName(person, index)}</span>
          <Pencil size={12} />
        </button>
      ))}
    </div>
  );
}

export function RecordingBackgroundLine() {
  const context = useRecordingContext();
  return (
    <div className="recording-context-line">
      <button
        disabled={!context.dateEditable || context.busy}
        title={context.background?.timezone || ''}
        aria-label={tr('编辑文稿时间')}
        onClick={context.editDate}
      >
        <Calendar size={14} />
        <span>{backgroundTimeLabel(context.background)}</span>
        <Pencil size={12} />
      </button>
      <EffectiveParticipants />
    </div>
  );
}
function DateEditor({
  background,
  busy,
  error,
  close,
  save,
}: {
  background: RecordingBackground;
  busy: boolean;
  error: string;
  close: () => void;
  save: (body: Record<string, unknown>) => Promise<void>;
}) {
  const context = useRecordingContext(),
    display = infoTime(
      background,
      (context.intelligence as (Intelligence & { report_time?: ReportDisplayTime }) | null)
        ?.report_time,
      context.intelligence?.ai_products?.minutes_map.published,
    );
  const zone = supportedZone(background.timezone);
  const original = background.meeting_at ?? background.recorded_at;
  const [text, setText] = useState(() => zonedInput(original, zone)),
    pane = useRef<HTMLDivElement>(null),
    parsed = parseZonedInput(text, zone, original);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    pane.current?.focus({ preventScroll: true });
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        e.stopImmediatePropagation();
        close();
      }
      if (e.key === 'Tab') {
        const controls = Array.from(
            pane.current?.querySelectorAll<HTMLElement>('input,button:not(:disabled)') || [],
          ),
          first = controls[0],
          last = controls.at(-1);
        if (
          e.shiftKey &&
          (document.activeElement === first || document.activeElement === pane.current)
        ) {
          e.preventDefault();
          last?.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key, true);
    return () => {
      document.removeEventListener('keydown', key, true);
      previous?.focus({ preventScroll: true });
    };
  }, [busy]);
  return (
    <div className="native-dialog-backdrop">
      <div
        className="speaker-editor native-dialog"
        ref={pane}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={tr('文稿时间')}
      >
        <header>
          <h3>{tr('文稿时间')}</h3>
          <button className="icon" disabled={busy} aria-label={tr('关闭文稿时间')} onClick={close}>
            <X size={20} />
          </button>
        </header>
        <div className="speaker-edit-fields">
          <p>
            {tr('填写原文对应的日期时间，用作理解“今天、明天”等表述；导入时间不代表事件发生时间。')}
          </p>
          <p>
            {tr('当前保存背景：')}
            {backgroundTimeLabel(background)}
          </p>
          <p className="date-source-note">
            {display.kind === 'report'
              ? tr('主卡日期为报告生成参考时间，不是已确认的会议时间。')
              : display.kind === 'recorded'
                ? tr('当前显示真实录音时间；保存后才确认会议时间。')
                : display.kind === 'meeting'
                  ? tr('已人工确认会议时间，取消不会修改。')
                  : tr('尚无已确认会议时间，填写并保存后确认。')}
          </p>
          <label>
            {tr('日期和时间 · {0}', zone)}
            <input
              type="datetime-local"
              aria-label={tr('文稿日期和时间')}
              disabled={busy}
              value={text}
              onChange={(e) => setText(e.target.value)}
            />
          </label>
          <button className="text-button" disabled={busy} onClick={() => setText('')}>
            {tr('清除人工确认')}
          </button>
          <p className="speaker-edit-hint">
            {background.recorded_at !== null
              ? tr('清除后使用真实录音时间作背景。')
              : tr('没有真实录音时间时，清除后保持会议日期未知。')}
            {tr('保存不会自动重新生成纪要。')}
          </p>
          <div className="speaker-edit-error" role="status">
            {error || (text && parsed === null ? tr('请选择有效日期时间') : '\u00a0')}
          </div>
        </div>
        <footer>
          <button disabled={busy} onClick={close}>
            {tr('取消')}
          </button>
          <button
            disabled={busy || (!!text && parsed === null)}
            onClick={() => void save({ meeting_at: text ? parsed : null, timezone: zone })}
          >
            {busy ? tr('正在保存') : tr('保存背景时间')}
          </button>
        </footer>
      </div>
    </div>
  );
}

export function AIStatusDot() {
  const context = useRecordingContext(),
    view = reportUpdateState(context.intelligence),
    running = context.requesting === 'report' || view.running;
  return running || view.required ? (
    <span
      className={'ai-generation-dot ' + (running ? 'running' : 'stale')}
      role="status"
      aria-label={running ? tr('报告更新中') : tr('报告待更新')}
    />
  ) : null;
}
export function GenerationControl({
  kind,
  enabled = true,
}: {
  kind: GenerationKind;
  enabled?: boolean;
}) {
  const context = useRecordingContext(),
    view = generationView(context.intelligence, kind),
    running = context.requesting === kind || view.running;
  return (
    <div
      className={
        'minutes-update generation-control ' +
        (running ? 'is-generating' : view.failed ? 'is-failed' : view.required ? 'is-stale' : '')
      }
      data-kind={kind}
      aria-busy={running}
      style={{ visibility: running || view.failed || view.required ? 'visible' : 'hidden' }}
      aria-hidden={!(running || view.failed || view.required)}
    >
      <span
        className="generation-label"
        title={
          view.reasons
            ? tr(
                '{0}待更新：{1}',
                kind === 'summary' ? tr('纪要与导图') : tr('独立摘要'),
                view.reasons,
              )
            : undefined
        }
        style={{ visibility: running || view.required || view.failed ? 'visible' : 'hidden' }}
      >
        <i />
        {running ? tr('更新中') : view.failed ? tr('更新失败') : tr('待更新')}
      </span>
      <button
        disabled={!enabled || !!context.requesting || view.running || !view.known}
        onClick={() => void context.regenerate(kind)}
      >
        {running ? (
          <LoaderCircle className="spin" size={14} />
        ) : view.failed ? (
          tr('重试')
        ) : (
          tr('更新')
        )}
      </button>
    </div>
  );
}

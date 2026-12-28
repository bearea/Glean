import { libraryZone } from './libraryTime';
import Login from './Login';
import Transcript from './Transcript';
import { t as tr, locale as uiLocale } from './i18n';
import { installation } from './installation';
import { language } from './i18n';
import CaptionImport, { AttachCaptions } from './CaptionImport';
import { KeyRound as ServiceKey } from 'lucide-react';
import { audioFilename } from './audioDownload';
import { archivedAudio } from './streamAudio';
import RecordingSources, { MixedCaptureControls } from './RecordingSources';
import ImportSheet from './ImportSheet';
import PlainTextTranscript from './PlainTextTranscript';
import { isTextMaterial, sourceLabel, materialLength } from './material';
import MobileSheet from './MobileSheet';
import EchoPage from './echo/EchoPage';
import EchoSettings from './echo/EchoSettings';
import { useEcho } from './echo/useEcho';
import { Radio } from 'lucide-react';
import { rememberAccount } from './accountPreference';
import { useMobileDetailBack } from './mobileGestures';
import RecordingShareMenu from './RecordingShareMenu';
import './TranscriptNavigation.css';
import { screenAwakeLabel } from './screenAwake';
import BrandMark from './BrandMark';
import { useFolderOrganization } from './useFolderOrganization';
import VoiceWaveform from './VoiceWaveform';
import { transcriptBody } from './transcriptRender';
import { DetailRequestGate, detailShell } from './detailNavigation';
import type { DetailRead } from './detailNavigation';
import { DetailLoadStatus, DetailTranscriptLoading, DetailAudioLoading } from './DetailLoading';
import type { LiveTranscriptContinuity } from './liveTranscriptLayout';
import './transcriptFollow.css';
import { allSelectedInRange, toggleSelectionRange } from './selectionRange';
import CaptureModeSheet, { CaptureIcon } from './CaptureModeSheet';
import { captureLabels } from './captureSources';
import { readCaptureMode, saveCaptureMode } from './capturePreference';
import type { CaptureMode } from './captureSources';
import { RecordingContextProvider, AIStatusDot } from './RecordingContext';
import SwipeRow from './SwipeRow';
import { useNativeDialog } from './NativeDialog';
import { captureOwner } from './captureLease';
import DetailMoreMenu from './DetailMoreMenu';
import TranscriptCopyButton from './TranscriptCopyButton';
import { ChatContext } from './ChatContext';
import StatusPill from './StatusPill';
import PullToRefresh from './PullToRefresh';
import { useEffect, useMemo, useRef, useState, useLayoutEffect } from 'react';
import {
  AudioLines,
  PanelLeftClose,
  PanelLeftOpen,
  Files,
  Upload,
  Search,
  Settings,
  ChevronRight,
  ChevronLeft,
  FileAudio,
  UserCircle,
  Type,
  Folder,
  Inbox,
  FolderOpen,
  MoreHorizontal,
  Minimize2,
  Pencil,
  Sparkles,
  ChevronDown,
  Headphones,
  MessageCircle,
  Pause,
  Play,
  Square,
  Download,
  Check,
  RefreshCw,
  ShieldCheck,
  CircleAlert,
  X,
  Library,
  LoaderCircle,
  CloudUpload,
  ListChecks,
  Trash2,
  Undo2,
} from 'lucide-react';
import { api, ApiError, clock, request, dateBucket, mergeRecordings, countLabel } from './api';
import type { User, Recording, Snapshot } from './api';
import { FileImport } from './import';
import type { ImportProgress } from './import';
import { SettingsSheet, HotwordsSheet, PasswordSheet } from './Sheets';
import { FolderSheet, MoveSheet } from './Folders';
import type { FolderData } from './Folders';
import BackToTop from './BackToTop';
import Editor from './Editor';
import RichDocument from './RichDocument';
import RichEditor from './RichEditor';
import Player from './Player';
import Chat from './Chat';
import type { KnowledgeSource } from './KnowledgeSources';
import Insights from './Insights';
import { awaitLocalAudioWrite, recovery } from './recovery';
import type { PendingAudio } from './recovery';
import { RecordingSession, errorMessage } from './session';
import type { LiveState } from './session';
const silentWave: number[] = Array(90).fill(0);
const statusNames: Record<string, string> = {
  file_uploaded: tr('原音已保存'),
  capture_only: tr('等待同步'),
  file_processing: tr('文件识别中'),
  created: tr('待录音'),
  streaming: tr('转写中'),
  completed: tr('已完成'),
  failed: tr('识别中断'),
  disconnected: tr('连接中断'),
  cancelled: tr('已取消'),
};
const active = (state: LiveState | null) =>
  !!state && ['preparing', 'recording', 'paused', 'finishing'].includes(state.phase);
function Brand({ small = false }: { small?: boolean }) {
  return (
    <div className={`brand ${small ? 'small' : ''}`}>
      <span className="brand-icon">
        <BrandMark size={small ? 37 : 45} />
      </span>
      <span>
        {tr('拾臻')}
        {language === 'zh' && <small>Glean</small>}
        <em>{tr('拾起点滴，臻藏所思。')}</em>
      </span>
    </div>
  );
}
function App() {
  const [, refreshServices] = useState(0);
  useEffect(() => {
    function refresh() {
      refreshServices((v) => v + 1);
    }
    window.addEventListener('glean:providers', refresh);
    return () => window.removeEventListener('glean:providers', refresh);
  }, []);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => {
    try {
      return localStorage.getItem('glean.sidebar-collapsed') === 'true';
    } catch {
      return false;
    }
  });
  useEffect(() => {
    try {
      localStorage.setItem('glean.sidebar-collapsed', String(sidebarCollapsed));
    } catch {}
  }, [sidebarCollapsed]);
  const [captureMode, setCaptureMode] = useState<CaptureMode>(readCaptureMode),
    [captureSheet, setCaptureSheet] = useState(false);
  useEffect(() => saveCaptureMode(captureMode), [captureMode]);
  const holdTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined),
    held = useRef(false);
  useEffect(() => () => clearTimeout(holdTimer.current), []);
  const closeCaptureSheet = useRef(() => setCaptureSheet(false)).current;
  const deleteDialogs = useNativeDialog(),
    logoutDialogs = useNativeDialog();
  const logoutPending = useRef(false);
  const [selectionMode, setSelectionMode] = useState(false),
    [selectedIds, setSelectedIds] = useState<Set<string>>(new Set()),
    [deletingIds, setDeletingIds] = useState<Set<string>>(new Set()),
    [lastTrashed, setLastTrashed] = useState<{ id: string; title: string }[]>([]),
    [restoringTrash, setRestoringTrash] = useState(false),
    [deleteFailures, setDeleteFailures] = useState<{ id: string; title: string; code: string }[]>(
      [],
    );
  const [user, setUser] = useState<User | null>(null),
    [checking, setChecking] = useState(true);
  useEffect(() => {
    if (user) rememberAccount(user.username);
  }, [user?.username]);
  const [records, setRecords] = useState<Recording[]>([]),
    [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState<Recording | null>(null),
    [query, setQuery] = useState('');
  const [detailGate] = useState(() => new DetailRequestGate());
  const [detailRead, setDetailRead] = useState<DetailRead | null>(null);
  const detailEntrySequence = useRef(0),
    [detailEntry, setDetailEntry] = useState<{
      sequence: number;
      id: string;
      autoMinutes: boolean;
      initialMinutes: boolean;
    } | null>(null);
  function cancelDetailRead() {
    detailGate.cancel();
    setDetailRead(null);
    setDetailEntry(null);
  }
  useEffect(() => () => detailGate.cancel(), [detailGate]);
  useEffect(() => {
    if (detailGate.id && detailGate.id !== selected?.recording_id) cancelDetailRead();
  }, [selected?.recording_id]);
  const [error, setError] = useState(''),
    [live, setLive] = useState<LiveState | null>(null);
  const transcriptContinuity = useRef<LiveTranscriptContinuity>({});
  if (!live) transcriptContinuity.current = {};
  const detailIdentity = useRef<string | null>(null);
  detailIdentity.current = live?.id || selected?.recording_id || null;
  const [globalReady, setGlobalReady] = useState(false),
    [globalUnavailable, setGlobalUnavailable] = useState(false);
  const folderReadSequence = useRef(0);
  const [folders, setFolders] = useState<FolderData | null>(null),
    [folder, setFolder] = useState('all');
  const libraryEpoch = useRef(0),
    inflightPages = useRef(new Set<string>()),
    loadedPages = useRef(new Set<string>()),
    sentinel = useRef<HTMLDivElement>(null);
  const [searchQuery, setSearchQuery] = useState(''),
    [pageError, setPageError] = useState('');
  const [editor, setEditor] = useState<'title' | 'text' | null>(null),
    [detailSearch, setDetailSearch] = useState(false),
    [searchText, setSearchText] = useState(''),
    [searchNext, setSearchNext] = useState(0),
    [showEdited, setShowEdited] = useState(false);
  const [minimized, setMinimized] = useState(false);
  const [sheet, setSheet] = useState<
    | 'settings'
    | 'providers'
    | 'password'
    | 'hotwords'
    | 'recording'
    | 'folders'
    | 'move'
    | 'echoSettings'
    | 'echoOptions'
    | 'echoProvider'
    | null
  >(null);
  const [hotwordsFromSettings, setHotwordsFromSettings] = useState(false);
  function openHotwords(fromSettings = false) {
    setHotwordsFromSettings(fromSettings);
    setSheet('hotwords');
  }
  function closeHotwords() {
    setSheet(hotwordsFromSettings ? 'settings' : null);
    setHotwordsFromSettings(false);
  }
  const [importOpen, setImportOpen] = useState(false);
  useEffect(() => setImportOpen(false), [user?.id || user?.username]);
  const [importProgress, setImportProgress] = useState<ImportProgress | null>(null);
  const importer = useRef<FileImport | null>(null);
  const [chat, setChat] = useState<{
    recordingId?: string;
    global?: boolean;
  } | null>(null);
  const libraryScroll = useRef(0);
  const recordingHistory = useRef(new Map<string, Recording>()),
    historyNavigation = useRef<() => void>(() => {});
  const historyOwner = user?.id || user?.user_id || user?.username;
  const [chatSuspended, setChatSuspended] = useState(false),
    [sourceNavigation, setSourceNavigation] = useState<{
      referenceVersion: number;
      currentVersion?: number;
    } | null>(null);
  useEffect(() => {
    setChatSuspended(false);
    setSourceNavigation(null);
  }, [chat]);
  useEffect(() => setShowEdited(false), [user?.id, selected?.recording_id]);
  // Start each authenticated home at its top, before paint; data loading never owns this scroll.
  useLayoutEffect(() => {
    if (!user || checking) return;
    libraryScroll.current = 0;
    window.scrollTo({ top: 0, left: 0, behavior: 'instant' });
  }, [user?.id || user?.user_id || user?.username, checking]);
  const [echoOpen, setEchoOpen] = useState(() => location.hash.startsWith('#echo'));
  const [echoDate, setEchoDate] = useState(() =>
    location.hash.startsWith('#echo/') ? location.hash.slice(6) : '',
  );
  const echoScroll = useRef(0),
    echoReturn = useRef(false);
  const globalOpen = !!chat?.global && !chatSuspended && !echoOpen;
  const echoModel = useEcho(historyOwner || '', !!user && echoOpen, echoDate, handleEchoError);
  function handleEchoError(e: unknown) {
    if (e instanceof ApiError && e.status === 401) handleError(e);
  }
  function openEcho(date = echoDate) {
    if (!echoOpen && !globalOpen && !detailVisible) libraryScroll.current = window.scrollY;
    setChatSuspended(true);
    setEchoDate(date);
    setEchoOpen(true);
    history.pushState({ gleanView: 'echo' }, '', date ? '#echo/' + date : '#echo');
    requestAnimationFrame(() =>
      window.scrollTo({
        top: date ? echoScroll.current : 0,
        behavior: 'instant',
      }),
    );
  }
  function leaveEcho() {
    echoScroll.current = window.scrollY;
    setEchoOpen(false);
    history.pushState(null, '', location.pathname + location.search);
    requestAnimationFrame(() =>
      window.scrollTo({ top: libraryScroll.current, behavior: 'instant' }),
    );
  }
  function echoNavigate(date: string) {
    echoScroll.current = 0;
    setEchoDate(date);
    history.pushState({ gleanView: 'echo' }, '', date ? '#echo/' + date : '#echo');
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  const detailVisible = !!(minimized ? selected : selected || live),
    wasDetailVisible = useRef(detailVisible);
  // Restore only on returning to the library, after its DOM has committed.
  useLayoutEffect(() => {
    if (wasDetailVisible.current && !detailVisible && !globalOpen)
      window.scrollTo({ top: libraryScroll.current, behavior: 'instant' });
    wasDetailVisible.current = detailVisible;
  }, [detailVisible, globalOpen]);

  function openGlobal() {
    if (echoOpen) {
      echoScroll.current = window.scrollY;
      setEchoOpen(false);
    }
    if (!globalOpen && !echoOpen) libraryScroll.current = window.scrollY;
    if (location.hash !== '#chat') history.pushState({ gleanView: 'chat' }, '', '#chat');
    setChat((previous) => (previous?.global ? previous : { global: true }));
    setChatSuspended(false);
    setSourceNavigation(null);
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  function leaveGlobal() {
    if (sourceNavigation) setSelected(null);
    setChatSuspended(true);
    setSourceNavigation(null);
    if (location.hash === '#chat') history.back();
    requestAnimationFrame(() =>
      window.scrollTo({ top: libraryScroll.current, behavior: 'instant' }),
    );
  }
  useEffect(() => {
    const previous = history.scrollRestoration;
    history.scrollRestoration = 'manual';
    return () => {
      history.scrollRestoration = previous;
    };
  }, []);
  useEffect(() => {
    if (historyOwner && history.state?.gleanView === 'recording') historyNavigation.current();
  }, [historyOwner]);
  useEffect(() => {
    const pop = () => historyNavigation.current();
    window.addEventListener('popstate', pop);
    return () => window.removeEventListener('popstate', pop);
  }, []);

  const [audioRecoveryStates, setAudioRecoveryStates] = useState<
    Record<string, 'checking' | 'pending' | 'uploading' | 'failed' | 'saved'>
  >({});
  const [pendingAudio, setPendingAudio] = useState<PendingAudio[]>([]),
    [recovering, setRecovering] = useState(false);
  const chatDrafts = useRef(new Map<string, string>());
  const epoch = useRef(0),
    memoryRecovery = useRef<PendingAudio[]>([]);
  const [notice, setNotice] = useState(''),
    [cursor, setCursor] = useState<string | null>(null);
  const session = useRef<RecordingSession | null>(null),
    input = useRef<HTMLInputElement>(null),
    player = useRef<HTMLAudioElement>(null);
  const mixedPreparation = live?.mixedPreparation;
  const cancelMixedPreparation = () => session.current?.cancelMixedPreparation();
  const cancelRecordingPreparation = () => {
    const current = session.current;
    if (current?.state.phase === 'preparing') current.cancelPreparation();
    else current?.cancelMixedPreparation();
  };
  useLayoutEffect(() => {
    if (minimized || echoOpen || globalOpen) cancelMixedPreparation();
  }, [minimized, echoOpen, globalOpen]);
  function authenticate(value: User, freshLogin = false) {
    cancelDetailRead();
    deleteDialogs.cancel();
    logoutDialogs.cancel();
    if (freshLogin) {
      setChat(null);
      setChatSuspended(false);
      setSourceNavigation(null);
      if (location.hash === '#chat' || history.state?.gleanView === 'recording')
        history.replaceState(null, '', location.pathname + location.search);
      recordingHistory.current.clear();
    }
    setSelectionMode(false);
    setSelectedIds(new Set());
    setDeletingIds(new Set());
    setLastTrashed([]);
    setRestoringTrash(false);
    setDeleteFailures([]);
    chatDrafts.current = new Map();
    epoch.current++;
    setRecords([]);
    setSelected(null);
    setLive(null);
    setError('');
    setCursor(null);
    setPendingAudio([]);
    setFolders(null);
    try {
      setFolder(sessionStorage.getItem('glean:folder:' + (value.id || value.username)) || 'all');
    } catch {
      setFolder('all');
    }
    setGlobalReady(false);
    setUser(value);
  }
  function invalidate() {
    cancelDetailRead();
    deleteDialogs.cancel();
    logoutDialogs.cancel();
    setSelectionMode(false);
    setSelectedIds(new Set());
    setDeletingIds(new Set());
    setLastTrashed([]);
    setRestoringTrash(false);
    setDeleteFailures([]);
    chatDrafts.current = new Map();
    epoch.current++;
    importer.current?.dispose();
    importer.current = null;
    setImportProgress(null);
    const previous = session.current;
    session.current = null;
    if (previous)
      void previous.preserveAndClose().catch(() => {
        if (previous.state.audio && previous.state.id)
          memoryRecovery.current.push({
            key: recovery.key(previous.ownerId(), previous.state.id),
            owner: previous.ownerId(),
            recordingId: previous.state.id,
            title: previous.state.title,
            audio: previous.state.audio,
            incomplete: previous.state.audioComplete === false,
            createdAt: Date.now(),
          });
      });
    setEditor(null);
    setSheet(null);
    setChat(null);
    setUser(null);
    setRecords([]);
    setSelected(null);
    setLive(null);
    setPendingAudio([]);
    setQuery('');
    setLoading(false);
  }
  const handleError = (e: unknown) => {
    if (e instanceof ApiError && e.status === 401) invalidate();
    setError(errorMessage(e));
  };
  const organization = useFolderOrganization(
    user ? `${user.id || user.user_id || user.username}:${epoch.current}` : null,
    (finished) => {
      refreshFolders();
      if (finished && !selected && !active(live) && !globalOpen && window.scrollY < 80)
        void load(false, true);
    },
    handleError,
  );
  async function load(more = false, quiet = false) {
    const pageCursor = more ? cursor : null,
      key = `${epoch.current}:${folder}:${searchQuery}:${pageCursor || 'initial'}`;
    if (inflightPages.current.has(key) || (more && (!pageCursor || loadedPages.current.has(key))))
      return;
    inflightPages.current.add(key);
    const generation = epoch.current,
      requestId = ++libraryEpoch.current;
    setLoading(true);
    setPageError('');
    try {
      const value = await api.list(pageCursor || undefined, folder, searchQuery);
      if (generation !== epoch.current || requestId !== libraryEpoch.current) return;
      if (!more) loadedPages.current.clear();
      loadedPages.current.add(key);
      setRecords((previous) => (more ? mergeRecordings(previous, value.items) : value.items));
      setCursor(value.next_cursor);
      return true;
    } catch (e) {
      if (generation === epoch.current && requestId === libraryEpoch.current) {
        setPageError(errorMessage(e));
        if (!quiet || (e instanceof ApiError && e.status === 401)) handleError(e);
        return false;
      }
    } finally {
      inflightPages.current.delete(key);
      if (generation === epoch.current && requestId === libraryEpoch.current) setLoading(false);
    }
  }
  useEffect(() => {
    if (query.trim() === searchQuery) return;
    const timer = setTimeout(() => {
      libraryEpoch.current++;
      setCursor(null);
      loadedPages.current.clear();
      setRecords([]);
      setSearchQuery(query.trim());
    }, 300);
    return () => clearTimeout(timer);
  }, [query, searchQuery]);
  useEffect(() => {
    let mounted = true;
    api
      .me()
      .then((value) => {
        if (mounted) authenticate(value.user);
      })
      .catch((e) => {
        if (mounted && !(e instanceof ApiError && e.status === 401)) setError(errorMessage(e));
      })
      .finally(() => {
        if (mounted) setChecking(false);
      });
    return () => {
      mounted = false;
    };
  }, []);
  useEffect(() => {
    if (!user) return;
    const generation = epoch.current;
    let pending = false,
      disposed = false;
    const renew = async () => {
      if (pending || disposed) return;
      pending = true;
      try {
        await api.me();
      } catch (e) {
        if (!disposed && generation === epoch.current && e instanceof ApiError && e.status === 401)
          handleError(e);
      } finally {
        pending = false;
      }
    };
    const visible = () => {
      if (document.visibilityState === 'visible') void renew();
    };
    const timer = setInterval(() => void renew(), 60000);
    document.addEventListener('visibilitychange', visible);
    window.addEventListener('online', visible);
    return () => {
      disposed = true;
      clearInterval(timer);
      document.removeEventListener('visibilitychange', visible);
      window.removeEventListener('online', visible);
    };
  }, [user?.id, user?.user_id, user?.username]);
  useEffect(() => {
    if (user && globalReady && location.hash === '#chat') {
      setChat((previous) => (previous?.global ? previous : { global: true }));
      setChatSuspended(false);
    }
  }, [user?.id, globalReady]);
  function refreshGlobal() {
    const generation = epoch.current;
    void request('/api/chat/conversations')
      .then(() => {
        if (generation === epoch.current) {
          setGlobalReady(true);
          setGlobalUnavailable(false);
        }
      })
      .catch((e) => {
        if (generation !== epoch.current) return;
        if (e instanceof ApiError && e.status === 401) {
          handleError(e);
          return;
        }
        if (e instanceof ApiError && e.status === 404) {
          setGlobalReady(false);
          return;
        }
        setGlobalUnavailable(true);
      });
  }
  function refreshFolders() {
    const generation = epoch.current,
      sequence = ++folderReadSequence.current;
    void request<FolderData>('/api/folders')
      .then((value) => {
        if (generation === epoch.current && sequence === folderReadSequence.current) {
          setFolders(value);
          if (
            !['all', 'unfiled'].includes(folder) &&
            !value.items.some((item) => item.id === folder)
          )
            setFolder('all');
        }
      })
      .catch((e) => {
        if (e instanceof ApiError && e.status === 401 && generation === epoch.current)
          handleError(e);
      });
  }
  useEffect(() => {
    setSelectionMode(false);
    setSelectedIds(new Set());
    setDeleteFailures([]);
  }, [folder, searchQuery, user?.id, selected?.recording_id, globalOpen]);
  function protectedRecording(record: Recording) {
    return (
      (active(live) && live?.id === record.recording_id) ||
      !!(live?.id === record.recording_id && live.audio && !live.synced) ||
      (importProgress?.recordingId === record.recording_id &&
        ['preparing', 'checking', 'uploading', 'saving', 'submitting'].includes(
          importProgress.phase,
        )) ||
      record.status === 'streaming' ||
      pendingAudio.some((item) => !item.synced && item.recordingId === record.recording_id)
    );
  }
  function toggleSelected(id: string) {
    setSelectedIds((previous) => {
      const next = new Set(previous);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }
  async function trashRecordings(items: Recording[], batch = false) {
    const allowed = items.filter(
      (item) => !protectedRecording(item) && !deletingIds.has(item.recording_id),
    );
    if (!allowed.length) return;
    const generation = epoch.current;
    try {
      const capability = await request<{ recording_delete_mode?: string }>('/api/asr/capabilities');
      if (capability.recording_delete_mode !== 'soft')
        throw new Error(tr('服务器暂未确认软删除，未进行删除'));
    } catch (e) {
      if (generation === epoch.current) handleError(e);
      return;
    }
    if (generation !== epoch.current) return;
    if (
      !(await deleteDialogs.confirm({
        title:
          allowed.length === 1 ? tr('删除这条录音？') : tr('删除 {0} 条录音？', allowed.length),
        body: tr(
          '将移到已删除，原音、文字和纪要保留，可以恢复。全局历史回答保留，相关引用暂时不可用。',
        ),
        confirmText: tr('移到已删除'),
        danger: true,
      }))
    )
      return;
    if (generation !== epoch.current) return;
    const ids = allowed.map((item) => item.recording_id);
    setDeletingIds((previous) => new Set([...previous, ...ids]));
    libraryEpoch.current++;
    setLoading(false);
    setDeleteFailures([]);
    try {
      let deleted: string[],
        failed: { recording_id: string; code: string }[] = [];
      if (batch) {
        const result = await request<{
          delete_mode: string;
          deleted: string[];
          already_deleted: string[];
          failed: { recording_id: string; code: string }[];
        }>('/api/asr/recordings/trash', {
          method: 'POST',
          body: JSON.stringify({
            recording_ids: ids,
            clear_related_chat: false,
          }),
        });
        if (result.delete_mode !== 'soft') throw new Error(tr('服务器尚未确认软删除，列表已保留'));
        deleted = [...result.deleted, ...result.already_deleted];
        failed = result.failed;
      } else {
        const result = await request<{
          delete_mode: string;
          restorable: boolean;
        }>(`/api/asr/recordings/${encodeURIComponent(ids[0])}/trash`, {
          method: 'POST',
        });
        if (result.delete_mode !== 'soft' || !result.restorable)
          throw new Error(tr('服务器尚未确认可恢复软删除'));
        deleted = [ids[0]];
      }
      if (generation !== epoch.current) return;
      const successful = new Set(deleted);
      setRecords((previous) => previous.filter((item) => !successful.has(item.recording_id)));
      setSelectedIds((previous) => new Set([...previous].filter((id) => !successful.has(id))));
      setLastTrashed((previous) =>
        Array.from(
          new Map(
            [
              ...previous,
              ...allowed
                .filter((item) => successful.has(item.recording_id))
                .map((item) => ({ id: item.recording_id, title: item.title })),
            ].map((item) => [item.id, item]),
          ).values(),
        ),
      );
      setDeleteFailures(
        failed.map((item) => ({
          id: item.recording_id,
          title:
            allowed.find((record) => record.recording_id === item.recording_id)?.title ||
            tr('录音'),
          code: item.code,
        })),
      );
      if (!failed.length) {
        setSelectionMode(false);
        setSelectedIds(new Set());
      }
      if (
        (selected && successful.has(selected.recording_id)) ||
        (live?.id && successful.has(live.id))
      ) {
        player.current?.pause();
        session.current?.dispose();
        session.current = null;
        setSelected(null);
        setLive(null);
        setSourceNavigation(null);
      }
      for (const id of successful)
        window.dispatchEvent(
          new CustomEvent('glean:recording-availability', {
            detail: { id, available: false },
          }),
        );
      refreshFolders();
    } catch (e) {
      if (generation === epoch.current) handleError(e);
    } finally {
      if (generation === epoch.current)
        setDeletingIds((previous) => new Set([...previous].filter((id) => !ids.includes(id))));
    }
  }
  async function restoreTrashed() {
    if (restoringTrash || !lastTrashed.length) return;
    const generation = epoch.current,
      items = lastTrashed;
    setRestoringTrash(true);
    const results = await Promise.allSettled(
      items.map(async (item) => ({
        item,
        record: await request<Recording>(
          `/api/asr/recordings/${encodeURIComponent(item.id)}/restore`,
          { method: 'POST' },
        ),
      })),
    );
    if (generation !== epoch.current) return;
    const unauthorized = results.find(
      (result) =>
        result.status === 'rejected' &&
        result.reason instanceof ApiError &&
        result.reason.status === 401,
    );
    if (unauthorized?.status === 'rejected') {
      handleError(unauthorized.reason);
      return;
    }
    const restored: Recording[] = [],
      failed: { id: string; title: string }[] = [];
    results.forEach((result, index) => {
      if (result.status === 'fulfilled') {
        restored.push(result.value.record);
        window.dispatchEvent(
          new CustomEvent('glean:recording-availability', {
            detail: { id: result.value.item.id, available: true },
          }),
        );
      } else {
        failed.push(items[index]);
        handleError(result.reason);
      }
    });
    if (generation !== epoch.current) return;
    if (!searchQuery)
      setRecords((previous) => {
        const existing = new Set(previous.map((item) => item.recording_id));
        return [
          ...previous,
          ...restored.filter(
            (item) =>
              !existing.has(item.recording_id) &&
              (folder === 'all' ||
                (folder === 'unfiled' && !item.folder_id) ||
                item.folder_id === folder),
          ),
        ].sort((a, b) => b.created_at - a.created_at);
      });
    else void load();
    setLastTrashed(failed);
    setRestoringTrash(false);
    refreshFolders();
    if (!failed.length) setNotice(tr('已恢复 {0} 条录音', restored.length));
  }
  function chooseFolder(value: string) {
    if (value === folder) return;
    if (user)
      try {
        sessionStorage.setItem('glean:folder:' + (user.id || user.username), value);
      } catch {}
    libraryEpoch.current++;
    setRecords([]);
    setCursor(null);
    setFolder(value);
  }
  useEffect(() => {
    if (user) {
      void load();
      refreshFolders();
    }
  }, [folder, searchQuery, user?.id, selected?.recording_id, globalOpen]);
  useEffect(() => {
    if (user) {
      refreshFolders();
      refreshGlobal();
    }
  }, [user]);
  useEffect(() => {
    if (!user || active(live) || live?.syncing) return;
    const generation = epoch.current,
      owner = user.id || user.user_id || user.username;
    let cancelled = false;
    const valid = () => !cancelled && generation === epoch.current;
    void (async () => {
      let items: PendingAudio[];
      try {
        items = await recovery.list(owner, true);
      } catch {
        items = [];
      }
      if (!valid()) return;
      items = [
        ...items,
        ...memoryRecovery.current.filter(
          (item) => item.owner === owner && !items.some((saved) => saved.key === item.key),
        ),
      ];
      setPendingAudio(items);
      setAudioRecoveryStates(Object.fromEntries(items.map((item) => [item.key, 'checking'])));
      setAudioRecoveryStates(
        Object.fromEntries(
          items.map((item) => [
            item.key,
            item.synced
              ? 'saved'
              : item.archiveChecked || item.incomplete || item.kind === 'file'
                ? 'pending'
                : 'checking',
          ]),
        ),
      );
      // Migrate legacy copies once; never upload automatically or recheck archived audio.
      for (const item of items) {
        if (!valid()) return;
        if (!item.synced) {
          try {
            const status = await request<{ dismissed: boolean }>(
              `/api/asr/recordings/${encodeURIComponent(item.recordingId)}/recovery-status`,
            );
            if (!valid()) return;
            if (status.dismissed) {
              setPendingAudio((previous) => previous.filter((row) => row.key !== item.key));
              continue;
            }
          } catch (e) {
            if (!valid()) return;
            if (e instanceof ApiError && e.status === 401) {
              handleError(e);
              return;
            }
          }
        }
        if (item.synced || item.archiveChecked || item.incomplete || item.kind === 'file') continue;
        try {
          const saved = await archivedAudio(item.audio, await api.audioStatus(item.recordingId));
          if (!valid()) return;
          await recovery.markArchiveChecked(item);
          if (saved) await recovery.markSynced(owner, item.recordingId);
          if (!valid()) return;
          setPendingAudio((previous) =>
            previous.map((row) =>
              row.key === item.key ? { ...row, archiveChecked: true, synced: saved } : row,
            ),
          );
          setAudioRecoveryStates((previous) => ({
            ...previous,
            [item.key]: saved ? 'saved' : 'pending',
          }));
        } catch (e) {
          if (!valid()) return;
          if (e instanceof ApiError && e.status === 401) {
            handleError(e);
            return;
          }
          await recovery.markArchiveChecked(item).catch(() => {});
          if (valid())
            setAudioRecoveryStates((previous) => ({
              ...previous,
              [item.key]: 'failed',
            }));
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [user, live?.phase, live?.syncing, live?.synced]);

  useEffect(() => {
    if (
      !selected ||
      live ||
      importProgress ||
      (detailRead?.id === selected.recording_id && detailRead.phase !== 'ready') ||
      !['file_processing', 'file_uploaded'].includes(selected.status)
    )
      return;
    const id = selected.recording_id,
      generation = epoch.current;
    let cancelled = false,
      timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const record = await api.get(id);
        if (cancelled || generation !== epoch.current) return;
        setSelected((previous) =>
          previous?.recording_id === id ? { ...previous, ...record } : previous,
        );
        if (record.status === 'file_processing') timer = setTimeout(poll, 2500);
      } catch (e) {
        if (!cancelled && generation === epoch.current) handleError(e);
      }
    };
    if (selected.status === 'file_processing') void poll();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [selected?.recording_id, selected?.status, live, importProgress, detailRead?.phase]);
  useEffect(() => {
    const unload = (event: BeforeUnloadEvent) => {
      const pending = importer.current?.state;
      const recording = session.current?.state;
      if (
        (pending &&
          ['preparing', 'checking', 'uploading', 'saving', 'submitting'].includes(pending.phase)) ||
        (active(recording || null) && (!recording?.mixedPreparation || !!recording.id)) ||
        (recording?.audio && !recording.synced)
      ) {
        event.preventDefault();
        event.returnValue = '';
      }
    };
    const offline = () => {
      if (active(session.current?.state || null))
        setNotice(tr('网络已离线，连接中断时请保存原音；识别不会自动重放。'));
    };
    const pagehide = () => cancelMixedPreparation();
    window.addEventListener('beforeunload', unload);
    window.addEventListener('offline', offline);
    window.addEventListener('pagehide', pagehide);
    return () => {
      window.removeEventListener('beforeunload', unload);
      window.removeEventListener('offline', offline);
      window.removeEventListener('pagehide', pagehide);
      pagehide();
    };
  }, []);
  useEffect(() => {
    if (!mixedPreparation || typeof IntersectionObserver === 'undefined') return;
    const current = session.current;
    const root = document.documentElement;
    const observer = new IntersectionObserver(([entry]) => {
      // The DSH sidebar can hide its iframe without unloading the document.
      if (entry && !entry.isIntersecting && !root.getClientRects().length)
        current?.cancelMixedPreparation();
    });
    observer.observe(root);
    return () => observer.disconnect();
  }, [mixedPreparation]);
  useEffect(() => {
    if (
      sheet === 'echoSettings' ||
      sheet === 'echoOptions' ||
      (!sheet && (!chat || chatSuspended || chat.global) && !editor)
    )
      return;
    const previous = document.activeElement as HTMLElement | null,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const focusable = () => {
      const dialog = Array.from(document.querySelectorAll<HTMLElement>('[role=dialog]'))
        .filter((element) => element.getClientRects().length > 0)
        .at(-1);
      return Array.from(
        dialog?.querySelectorAll<HTMLElement>(
          'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href]',
        ) || [],
      ).filter((element) => element.offsetParent !== null);
    };
    focusable()[0]?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (sheet === 'password' && document.querySelector('.password-sheet[aria-busy=true]'))
          return;
        if (sheet === 'hotwords') closeHotwords();
        else if (sheet === 'password') setSheet('settings');
        else if (sheet === 'settings' && document.querySelector('.api-keys-sheet'))
          document.querySelector<HTMLButtonElement>('.api-keys-sheet>header>button')?.click();
        else if (sheet) setSheet(null);
        else if (editor) setEditor(null);
        else {
          setChatSuspended(true);
          setSourceNavigation(null);
        }
      }
      if (event.key === 'Tab') {
        const controls = focusable(),
          first = controls[0],
          last = controls.at(-1);
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last?.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first?.focus();
        }
      }
    };
    document.addEventListener('keydown', key);
    return () => {
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, [sheet, chat, editor, chatSuspended, hotwordsFromSettings]);
  // Event callbacks may outlive a meter render; consult the session ref before navigation cleanup.
  function navigationSession() {
    return session.current?.state || live;
  }
  async function readDetail(record: Recording, onLoaded?: (record: Recording) => void) {
    const ticket = detailGate.begin(record.recording_id, epoch.current);
    const request = {
      id: record.recording_id,
      promise: api.get(record.recording_id, ticket.controller.signal).then((full) => {
        if (full.recording_id !== record.recording_id)
          throw new Error(tr('录音详情响应不匹配，请重试'));
        return full;
      }),
      signal: ticket.controller.signal,
    };
    setDetailRead({
      id: record.recording_id,
      phase: 'loading',
      error: '',
      request,
    });
    try {
      const full = await request.promise;
      if (!detailGate.accepts(ticket, epoch.current)) return;
      setSelected((previous) =>
        previous?.recording_id === record.recording_id ? { ...previous, ...full } : previous,
      );
      setDetailRead({
        id: record.recording_id,
        phase: 'ready',
        error: '',
        request,
      });
      onLoaded?.(full);
    } catch (e) {
      if (!detailGate.accepts(ticket, epoch.current)) return;
      if (e instanceof ApiError && e.status === 401) {
        handleError(e);
        return;
      }
      setDetailRead({
        id: record.recording_id,
        phase: 'error',
        error:
          e instanceof ApiError && e.status === 404
            ? tr('录音已删除或当前账户无权查看')
            : errorMessage(e),
        request,
      });
    }
  }
  function enterDetail(record: Recording, origin: 'list' | 'source' | 'history') {
    recordingHistory.current.set(record.recording_id, record);
    if (origin !== 'history')
      history.pushState(
        {
          gleanView: 'recording',
          id: record.recording_id,
          owner: historyOwner,
        },
        '',
        '#recording=' + encodeURIComponent(record.recording_id),
      );
    if (!globalOpen && !detailVisible) libraryScroll.current = window.scrollY;
    setDetailEntry({
      sequence: ++detailEntrySequence.current,
      id: record.recording_id,
      initialMinutes:
        origin === 'list' && record.status === 'completed' && record.summary_status === 'ready',
      autoMinutes:
        origin === 'list' &&
        ['completed', 'unknown', undefined].includes(record.status) &&
        (!record.summary_status || record.summary_status === 'ready'),
    });
    session.current?.dispose();
    session.current = null;
    setLive(null);
    setMinimized(false);
    importer.current?.dispose();
    importer.current = null;
    setImportProgress(null);
    setSelected(detailShell(record));
    setSearchText('');
    setDetailSearch(false);
    setShowEdited(false);
    setError('');
    setNotice('');
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  function open(record: Recording) {
    if (active(navigationSession())) {
      setNotice(tr('录音正在继续，点击右下角回到当前录音。'));
      return;
    }
    const current = navigationSession();
    if (current?.audio && !current.synced) {
      setError(tr('请先同步或下载当前原音，再打开其他录音'));
      return;
    }
    enterDetail(record, 'list');
    void readDetail(record);
  }
  async function openSourceRecording(source: KnowledgeSource) {
    if (active(navigationSession())) throw new Error(tr('请先结束当前录音，再打开其他完整录音'));
    if (captureOwner()) throw new Error(tr('请先停止语音输入，再打开完整录音'));
    const current = navigationSession();
    if (current?.audio && !current.synced)
      throw new Error(tr('请先同步或下载当前原音，再打开其他录音'));
    const shell: Recording = records.find(
      (record) => record.recording_id === source.recording_id,
    ) || {
      source_type: source.recording_context?.source_type,
      recording_id: source.recording_id,
      title: source.title || tr('来源录音'),
      created_at: Number.NaN,
      status: source.status || 'unknown',
      latest_result: null,
    };
    enterDetail(shell, 'source');
    setSourceNavigation({ referenceVersion: source.minutes_version });
    setChatSuspended(true);
    void readDetail(shell, (full) =>
      setSourceNavigation((previous) =>
        previous ? { ...previous, currentVersion: full.minutes_version } : previous,
      ),
    );
  }
  function beginImport(file: Blob, title: string, recordingId: string | null = null) {
    if (!globalOpen && !detailVisible) libraryScroll.current = window.scrollY;
    if (active(live) || (importProgress && !['completed', 'failed'].includes(importProgress.phase)))
      return;
    cancelDetailRead();
    session.current?.dispose();
    session.current = null;
    setLive(null);
    setSelected(null);
    setError('');
    const generation = epoch.current;
    importer.current?.dispose();
    const value = (importer.current = new FileImport(
      file,
      title,
      user!.id || user!.user_id || user!.username,
      (state) => {
        if (generation !== epoch.current || importer.current !== value) return;
        setImportProgress(state);
        if (state.recordingId)
          setSelected(
            (previous) =>
              previous || {
                recording_id: state.recordingId!,
                title,
                created_at: Date.now() / 1000,
                status: 'file_uploaded',
                latest_result: null,
              },
          );
      },
      (record) => {
        if (generation === epoch.current && importer.current === value) {
          setSelected(record);
          setImportProgress(null);
          void load();
        }
      },
      () => {
        if (generation === epoch.current)
          handleError(new ApiError(401, tr('登录已过期，原文件已保留在本机，请重新登录')));
      },
      recordingId,
    ));
    setImportProgress(value.state);
    void value.start();
  }
  function start(file?: File, withoutFolder = false) {
    if (active(live)) {
      setMinimized(false);
      return;
    }
    if (captureOwner()) {
      setError(tr('已有声音采集正在进行或结束，请先停止语音输入后再开始录音'));
      return;
    }
    setMinimized(false);
    importer.current?.dispose();
    importer.current = null;
    setImportProgress(null);
    if (live?.audio && !live.synced) {
      setError(tr('请先同步或下载本次原音，再返回列表开始新录音。'));
      return;
    }
    cancelDetailRead();
    session.current?.dispose();
    setError('');
    setNotice('');
    setSelected(null);
    const title = file
      ? file.name.replace(/\.[^.]+$/, '')
      : tr(
          '新录音 {0}',
          new Date().toLocaleString(uiLocale, {
            timeZone: libraryZone,
            month: 'numeric',
            day: 'numeric',
            hour: '2-digit',
            minute: '2-digit',
            hour12: false,
          }),
        );
    const generation = epoch.current;
    if (!globalOpen && !detailVisible) libraryScroll.current = window.scrollY;
    const value = (session.current = new RecordingSession(
      title,
      user!.id || user!.user_id || user!.username,
      (state) => {
        if (generation === epoch.current && session.current === value) setLive(state);
      },
      () => {
        if (generation === epoch.current)
          handleError(new ApiError(401, tr('登录已过期，原音已保留在本机，请重新登录')));
      },
      !file && !withoutFolder && folder !== 'all' && folder !== 'unfiled'
        ? {
            id: folder,
            name: folders?.items.find((item) => item.id === folder)?.name || tr('当前文件夹'),
          }
        : undefined,
      !file && !installation.live_asr,
    ));
    setLive(value.state);
    player.current?.pause();
    document.querySelectorAll<HTMLMediaElement>('audio,video').forEach((media) => media.pause());
    void value.start(file, captureMode);
  }
  function leaveDetail() {
    if (active(navigationSession())) return;
    importer.current?.dispose();
    importer.current = null;
    setImportProgress(null);
    const current = navigationSession();
    if (current?.audio && !current.synced) {
      setError(tr('请先同步或下载原音。未同步副本也会保留在本机供同一账户恢复。'));
      return;
    }
    if (selected && detailRead?.id === selected.recording_id && detailRead.phase === 'ready')
      setRecords((previous) =>
        previous.map((item) =>
          item.recording_id === selected.recording_id ? { ...item, ...selected } : item,
        ),
      );
    const refreshLibrary = !!live || !!importProgress;
    cancelDetailRead();
    session.current?.dispose();
    session.current = null;
    setLive(null);
    setSelected(null);
    setError('');
    setNotice('');
    if (refreshLibrary) void load();
  }
  function back() {
    const current = navigationSession();
    if (active(current)) return;
    if (current?.audio && !current.synced) {
      leaveDetail();
      return;
    }
    if (history.state?.gleanView === 'recording' && history.state.owner === historyOwner) {
      history.back();
      return;
    }
    leaveDetail();
  }
  historyNavigation.current = () => {
    cancelMixedPreparation();
    if (location.hash.startsWith('#echo')) {
      setEchoOpen(true);
      setEchoDate(location.hash.startsWith('#echo/') ? location.hash.slice(6) : '');
      setChatSuspended(true);
      return;
    }
    if (echoOpen) setEchoOpen(false);
    const state = history.state;
    if (state?.gleanView === 'recording' && state.owner === historyOwner) {
      const pending = navigationSession();
      if (active(pending) || (pending?.audio && !pending.synced)) {
        setMinimized(pending?.id !== state.id);
        setSelected(null);
        setChatSuspended(true);
        return;
      }
      if (selected?.recording_id !== state.id) {
        const record = recordingHistory.current.get(state.id) ||
          records.find((item) => item.recording_id === state.id) || {
            recording_id: state.id,
            title: tr('正在读取录音'),
            created_at: Number.NaN,
            status: 'unknown',
            latest_result: null,
          };
        if (record) {
          enterDetail(record, 'history');
          void readDetail(record);
        }
      }
      setChatSuspended(true);
      return;
    }
    const current = navigationSession();
    if (active(current) || (current?.audio && !current.synced)) {
      setMinimized(true);
      setSelected(null);
    } else if (detailVisible) leaveDetail();
    setSourceNavigation(null);
    if (location.hash === '#chat') {
      setChat((previous) => (previous?.global ? previous : { global: true }));
      setChatSuspended(false);
    } else {
      setChatSuspended(true);
      setSourceNavigation(null);
      requestAnimationFrame(() =>
        window.scrollTo({ top: libraryScroll.current, behavior: 'instant' }),
      );
    }
  };
  async function logout() {
    if (active(navigationSession()) || recovering || logoutPending.current) return;
    const generation = epoch.current;
    logoutPending.current = true;
    try {
      const confirmed = await logoutDialogs.confirm({
        title: tr('退出登录？'),
        body: tr('退出后需要重新登录才能访问录音。'),
        confirmText: tr('退出登录'),
        danger: true,
      });
      if (!confirmed || generation !== epoch.current || active(navigationSession()) || recovering)
        return;
      if (session.current?.state.audio && !session.current.state.synced)
        await session.current.preserveAndClose();
      if (generation !== epoch.current) return;
      await api.logout();
      if (generation === epoch.current) invalidate();
    } catch (e) {
      if (generation === epoch.current)
        setError(
          tr('退出未完成，原音保留在当前页面。请先下载原音，或检查本地存储后重试。') +
            errorMessage(e),
        );
    } finally {
      logoutPending.current = false;
    }
  }
  async function recover(item: PendingAudio) {
    if (item.synced) return;
    if (item.incomplete) {
      setError(
        tr('当前只有可用片段，完整原音仍待本地存储恢复；请先下载片段，不会将片段冒充完整原音上传'),
      );
      return;
    }
    if (item.kind === 'file') {
      beginImport(item.audio, item.title, item.recordingId);
      return;
    }
    const generation = epoch.current;
    setError('');
    setRecovering(true);
    setAudioRecoveryStates((previous) => ({
      ...previous,
      [item.key]: 'checking',
    }));
    let saved = false;
    try {
      // Read before uploading: a prior response may have been lost.
      try {
        saved = await archivedAudio(item.audio, await api.audioStatus(item.recordingId));
      } catch (e) {
        if (e instanceof ApiError && e.status === 401) throw e;
      }
      if (generation !== epoch.current) return;
      if (!saved) {
        setAudioRecoveryStates((previous) => ({
          ...previous,
          [item.key]: 'uploading',
        }));
        await api.upload(item.recordingId, item.audio);
        saved = true;
      }
      if (generation !== epoch.current) return;
      memoryRecovery.current = memoryRecovery.current.filter((row) => row.key !== item.key);
      setPendingAudio((previous) =>
        previous.map((row) => (row.key === item.key ? { ...row, synced: true } : row)),
      );
      setAudioRecoveryStates((previous) => ({
        ...previous,
        [item.key]: 'saved',
      }));
      void load();
      await awaitLocalAudioWrite(recovery.markSynced(item.owner, item.recordingId));
    } catch (e) {
      if (generation === epoch.current) {
        setAudioRecoveryStates((previous) => ({
          ...previous,
          [item.key]: saved ? 'saved' : 'failed',
        }));
        handleError(e);
      }
    } finally {
      if (generation === epoch.current) setRecovering(false);
    }
  }
  useEffect(() => {
    if (live?.recordOnly && live.phase === 'completed' && live.synced && !live.syncing)
      void editedSaved();
  }, [live?.recordOnly, live?.phase, live?.synced, live?.syncing, live?.id]);

  async function editedSaved() {
    const id = selected?.recording_id || live?.id,
      generation = epoch.current;
    if (!id) return;
    try {
      const record = await api.get(id);
      if (generation !== epoch.current || detailIdentity.current !== id) return;
      if (!live || live.synced) {
        session.current?.dispose();
        session.current = null;
        setLive(null);
      }
      setSelected(record);
      setEditor(null);
      void load();
    } catch (e) {
      if (generation === epoch.current && detailIdentity.current === id) handleError(e);
    }
  }
  async function shareContent(title: string, text: string) {
    if (navigator.share) {
      try {
        await navigator.share({ title, text });
      } catch (e) {
        if (!(e instanceof DOMException && e.name === 'AbortError')) handleError(e);
      }
    } else downloadText(title, text);
  }
  function shareRecording() {
    return shareContent(
      selected?.title || live?.title || tr('拾臻录音'),
      showEdited && typeof selected?.edited_text === 'string'
        ? selected.edited_text
        : transcriptBody(selected?.latest_result || live?.snapshot || null),
    );
  }
  useEffect(() => {
    const element = sentinel.current;
    if (!element || !cursor || loading || pageError) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void load(true);
      },
      { rootMargin: '250px' },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [cursor, loading, pageError, folder, searchQuery, selected, live, minimized]);
  const snapshot = live ? live.snapshot : selected?.latest_result;
  const exportBody = useMemo(() => transcriptBody(snapshot || null), [snapshot]);
  useMobileDetailBack(
    !!user &&
      !!(minimized ? selected : selected || live) &&
      !globalOpen &&
      history.state?.gleanView !== 'recording' &&
      !active(live) &&
      !importProgress &&
      !recovering &&
      !sheet &&
      !editor,
    back,
  );
  if (checking)
    return (
      <div className="loading-page">
        <Brand />
        <LoaderCircle className="spin" />
        <p>{tr('正在打开你的记忆空间')}</p>
      </div>
    );
  if (!user) return <Login onLogin={(value) => authenticate(value, true)} outerError={error} />;
  const selectableIds = records
    .filter((item) => !protectedRecording(item))
    .map((item) => item.recording_id);
  const allLoadedSelected = allSelectedInRange(selectedIds, selectableIds);
  const visible = records;
  const groups = [...new Set(visible.map((r) => dayLabel(r.created_at)))];
  const detail = minimized ? selected : selected || live;
  const detailState = selected && detailRead?.id === selected.recording_id ? detailRead : null;
  const detailUnavailable = !!detailState && detailState.phase !== 'ready';
  const audioKnown =
    !!live ||
    typeof selected?.has_audio === 'boolean' ||
    typeof selected?.audio_stored === 'boolean' ||
    !!selected?.audio_url;
  const unresolvedAudio = pendingAudio.filter(
    (item) => !item.synced && audioRecoveryStates[item.key] !== 'saved',
  );
  const localOriginal = pendingAudio.find(
    (item) => item.recordingId === (live?.id || selected?.recording_id),
  );
  const audioUrl = live
    ? session.current?.audioUrl()
    : selected?.audio_url ||
      (selected?.has_audio || selected?.audio_stored
        ? `/api/asr/recordings/${selected.recording_id}/audio`
        : undefined);
  const textMaterial = isTextMaterial(selected);
  const hasEdited = typeof selected?.edited_text === 'string';
  const canRecoverSelected =
    !!selected &&
    ['failed', 'disconnected'].includes(selected.status) &&
    !!(selected.has_audio || selected.audio_url) &&
    !selected.latest_result?.is_final;
  const fileDetailNotice =
    selected && !importProgress && (selected.status === 'file_processing' || canRecoverSelected) ? (
      <div className="detail-file-state">
        {canRecoverSelected ? <FileAudio size={16} /> : <LoaderCircle className="spin" size={16} />}
        <span>
          {selected.status === 'file_processing'
            ? tr('原音已保存，正在补全转写；完成后整理纪要，仅覆盖实际采集内容。')
            : canRecoverSelected
              ? tr('原音已保存，可补全文字后整理纪要；仅覆盖实际采集内容。')
              : tr('文件已上传，等待提交识别。')}
        </span>
        {installation.file_asr && canRecoverSelected && (
          <button
            disabled={detailUnavailable}
            onClick={async () => {
              const id = selected.recording_id,
                owner = epoch.current;
              try {
                await request(`/api/asr/recordings/${id}/file-transcription`, {
                  method: 'POST',
                });
                if (owner === epoch.current)
                  setSelected((previous) =>
                    previous?.recording_id === id
                      ? { ...previous, status: 'file_processing' }
                      : previous,
                  );
              } catch (e) {
                if (owner === epoch.current && detailIdentity.current === id) handleError(e);
              }
            }}
          >
            {canRecoverSelected ? tr('补全文字并整理纪要') : tr('开始识别')}
          </button>
        )}
      </div>
    ) : null;
  const transcriptPanel = (
    <section className="transcript-card">
      <div className="transcript-header">
        {hasEdited ? (
          <div className="transcript-version-tabs" role="tablist" aria-label={tr('文本稿版本')}>
            <button
              role="tab"
              aria-selected={!showEdited}
              onClick={(event) => {
                event.currentTarget.focus({ preventScroll: true });
                setShowEdited(false);
              }}
            >
              {tr('原始文本稿')}
            </button>
            <button
              role="tab"
              aria-selected={showEdited}
              onClick={(event) => {
                event.currentTarget.focus({ preventScroll: true });
                setShowEdited(true);
              }}
            >
              {tr('编辑稿')}
            </button>
          </div>
        ) : (
          <h2>
            <AudioLines size={19} />
            {live?.recordOnly || selected?.status === 'file_uploaded'
              ? tr('原音')
              : live && active(live)
                ? tr('实时文字')
                : tr('文本稿')}
          </h2>
        )}
        {live?.recordOnly || selected?.status === 'file_uploaded' ? null : detailState ? (
          <DetailLoadStatus
            read={detailState}
            retry={() => {
              if (selected) void readDetail(selected);
            }}
          >
            {fileDetailNotice || (
              <>
                <span className="detail-read-complete" role="status">
                  {tr('详情已读取')}
                </span>
                <span className="detail-read-count">
                  {hasEdited && showEdited
                    ? Array.from(selected!.edited_text!).length
                    : Array.from(exportBody).length}{' '}
                  {tr('字')}
                </span>
              </>
            )}
          </DetailLoadStatus>
        ) : (
          <span>
            {hasEdited && showEdited
              ? Array.from(selected!.edited_text!).length
              : Array.from(exportBody).length}{' '}
            {tr('字')}
          </span>
        )}
      </div>
      {active(live) && <div className="live-follow-slot" />}
      {detailUnavailable ? (
        <DetailTranscriptLoading failed={detailState?.phase === 'error'} />
      ) : live?.recordOnly && active(live) ? (
        <div className="transcript-empty audio-only-empty" data-live-empty="true">
          <span className="listening-icon">
            <AudioLines size={32} />
          </span>
          <h3>
            {live.phase === 'paused'
              ? tr('已暂停')
              : live.phase === 'finishing'
                ? tr('正在保存')
                : tr('只录音')}
          </h3>
          <p>{tr('录音保存在本机，结束后同步到你的 Glean。不会调用语音服务。')}</p>
        </div>
      ) : selected?.status === 'file_uploaded' && !importProgress ? (
        <AttachCaptions
          key={selected.recording_id}
          id={selected.recording_id}
          refresh={() => void editedSaved()}
          onError={handleError}
        />
      ) : snapshot?.rich_document ? (
        <RichDocument
          id={selected?.recording_id}
          articleTitle={selected?.title}
          initial={snapshot.rich_document}
          query={searchText}
          next={searchNext}
          onError={handleError}
          onAsk={(image) =>
            window.dispatchEvent(
              new CustomEvent('glean:ask-image', {
                detail: {
                  recordingId: selected?.recording_id,
                  occurrence_id: image.id,
                  label: tr('图 ') + image.number + ' · ' + (image.caption || image.alt),
                },
              }),
            )
          }
        />
      ) : textMaterial ? (
        <PlainTextTranscript
          title={selected?.title}
          text={hasEdited && showEdited ? selected!.edited_text! : exportBody}
          query={searchText}
          next={searchNext}
          revision={(selected?.recording_id || '') + ':' + showEdited}
        />
      ) : (
        <Transcript
          onError={handleError}
          rememberReady={installation.voiceprint && Boolean(selected?.has_audio || live?.synced)}
          continuity={live ? transcriptContinuity.current : undefined}
          editedText={hasEdited && showEdited ? selected!.edited_text! : undefined}
          snapshot={snapshot || null}
          durationHint={selected?.duration_ms || (live?.seconds || 0) * 1000}
          player={player}
          playable={!!audioUrl}
          animateProvisional={live?.phase === 'recording'}
          live={!!live && active(live)}
          preparing={!!mixedPreparation}
          query={searchText}
          next={searchNext}
        />
      )}{' '}
      {snapshot?.utterances?.length && active(live) ? (
        <span className="live-tail">
          <span />
          {tr('文字会随识别结果实时修订')}
        </span>
      ) : null}
    </section>
  );
  return (
    <RecordingContextProvider
      textSource={textMaterial}
      recordRequest={detailState?.request}
      id={globalOpen ? undefined : live?.id || selected?.recording_id}
      editable={!active(live) && !!snapshot?.is_final}
      allowDateEdit={!active(live)}
      onError={handleError}
    >
      <ChatContext.Provider
        value={{
          ownerId: user.id || user.user_id || user.username,
          drafts: chatDrafts.current,
          microphoneBusy: active(live),
          onOpenRecording: openSourceRecording,
        }}
      >
        <div
          className={
            'app-shell' +
            (sidebarCollapsed ? ' sidebar-collapsed' : '') +
            (globalOpen ? ' global-chat-open' : '')
          }
        >
          <aside className="sidebar" id="workspace-sidebar">
            <Brand />
            <div className="sidebar-section">
              <span>{tr('工作空间')}</span>
              <button
                className="sidebar-toggle"
                aria-label={sidebarCollapsed ? tr('展开侧栏') : tr('收起侧栏')}
                title={sidebarCollapsed ? tr('展开侧栏') : tr('收起侧栏')}
                aria-expanded={!sidebarCollapsed}
                aria-controls="workspace-sidebar"
                onClick={() => setSidebarCollapsed((value) => !value)}
              >
                {sidebarCollapsed ? <PanelLeftOpen size={18} /> : <PanelLeftClose size={18} />}
              </button>
            </div>
            <button
              aria-current={echoOpen ? 'page' : undefined}
              title={tr('每日回响')}
              aria-label={tr('每日回响')}
              className={'nav ' + (echoOpen ? 'active' : '')}
              onClick={() => openEcho()}
            >
              <Radio size={19} />
              {tr('每日回响')}
              {echoModel.unread > 0 && <i className="echo-dot echo-nav-dot" />}
            </button>
            <button
              aria-label={tr('臻藏')}
              title={tr('臻藏')}
              className={'nav ' + (!globalOpen && !echoOpen ? 'active' : '')}
              onClick={() => {
                if (echoOpen) {
                  leaveEcho();
                  return;
                }
                if (globalOpen) {
                  leaveGlobal();
                  return;
                }
                if (active(live)) setMinimized(true);
                else {
                  back();
                  chooseFolder('all');
                }
              }}
            >
              <Library size={19} />
              {tr('臻藏')}
            </button>
            {globalReady && (
              <button
                aria-label={installation.ai ? tr('问问 Glean') : tr('搜索原文')}
                title={installation.ai ? tr('问问 Glean') : tr('搜索原文')}
                className={'nav chat-nav ' + (globalOpen ? 'active' : '')}
                disabled={active(live)}
                onClick={openGlobal}
              >
                <MessageCircle size={18} />
                {installation.ai ? tr('问问 Glean') : tr('搜索原文')}
              </button>
            )}
            <div className="sidebar-folders">
              <div>
                <span>{tr('文件夹')}</span>
                <button
                  className="icon"
                  aria-label={tr('管理文件夹')}
                  aria-busy={organization.active}
                  title={organization.active ? tr('AI 正在整理文件夹') : tr('管理文件夹')}
                  onClick={() => setSheet('folders')}
                >
                  {organization.active ? (
                    <LoaderCircle size={17} className="spin" />
                  ) : (
                    <FolderOpen size={17} />
                  )}
                </button>
              </div>
              <div
                className="sidebar-folder-list ios-scroll"
                tabIndex={0}
                aria-label={tr('侧栏文件夹列表')}
              >
                <button
                  aria-label={tr('全部')}
                  title={tr('全部')}
                  className={`nav system-all ${folder === 'all' ? 'active' : ''}`}
                  aria-current={folder === 'all' ? 'page' : undefined}
                  onClick={() => {
                    if (!active(live)) {
                      if (echoOpen) leaveEcho();
                      if (globalOpen) leaveGlobal();
                      back();
                      chooseFolder('all');
                    }
                  }}
                >
                  <Files size={18} />
                  <span>{tr('全部')}</span>
                  <small>{countLabel(folders?.system.all_count || 0)}</small>
                </button>
                <button
                  aria-label={tr('未分类')}
                  title={tr('未分类')}
                  className={`nav system-unfiled ${folder === 'unfiled' ? 'active' : ''}`}
                  onClick={() => {
                    if (!active(live)) {
                      if (echoOpen) leaveEcho();
                      if (globalOpen) leaveGlobal();
                      back();
                      chooseFolder('unfiled');
                    }
                  }}
                >
                  <Inbox size={18} />
                  <span>{tr('未分类')}</span>
                  <small>{countLabel(folders?.system.unfiled_count || 0)}</small>
                </button>
                {folders?.items.map((item) => (
                  <button
                    key={item.id}
                    aria-label={item.name}
                    title={item.name}
                    className={`nav ${folder === item.id ? 'active' : ''}`}
                    onClick={() => {
                      if (!active(live)) {
                        if (echoOpen) leaveEcho();
                        if (globalOpen) leaveGlobal();
                        back();
                        chooseFolder(item.id);
                      }
                    }}
                  >
                    <Folder size={17} />
                    <span>{item.name}</span>
                    <small>{countLabel(item.count)}</small>
                  </button>
                ))}
              </div>
            </div>
            <div className="sidebar-note">
              <span>
                {tr('一段声音，一点灵感，')}
                <br />
                {tr('那些想留下的，随手收好。')}
              </span>
            </div>
            <div className="account">
              <button
                className="account-profile"
                aria-label={tr('账户与设置')}
                onClick={() => setSheet('settings')}
              >
                <span className="avatar">{user.username.slice(0, 1).toUpperCase()}</span>
                <span className="account-profile-copy">
                  <strong>{user.username}</strong>
                  <small>{tr('个人账户')}</small>
                </span>
              </button>
              <button
                className="icon"
                title={tr('设置')}
                aria-label={tr('打开账号设置')}
                onClick={() => setSheet('settings')}
              >
                <Settings size={18} />
              </button>
            </div>
          </aside>
          <main
            className={`main ${echoOpen ? 'echo-main' : globalOpen ? 'global-main' : detail ? 'detail-main' + (active(live) ? ' recording-detail' : '') + (textMaterial ? ' text-material' : '') + (detailState ? ' instant-detail' : '') : selectionMode ? 'selection-library-mode' : ''}`}
          >
            <header
              className="mobile-header"
              hidden={globalOpen || (!echoOpen && (!!detail || selectionMode))}
            >
              <div>
                <div className="ios-brand">
                  <BrandMark size={36} />
                  <strong>{echoOpen ? tr('回响') : tr('拾臻')}</strong>
                </div>
                <p>
                  {echoOpen
                    ? tr('念念不忘，必有回响。')
                    : active(live)
                      ? tr('录音中 · 点击右下角返回')
                      : tr('拾起点滴，臻藏所思。')}
                </p>
              </div>
              <div className="mobile-header-actions">
                <button
                  className="icon echo-toggle"
                  title={echoOpen ? tr('切换臻藏') : tr('每日回响')}
                  aria-label={
                    echoOpen
                      ? tr('切换臻藏')
                      : echoModel.unread > 0
                        ? tr('每日回响，有未读或补充')
                        : tr('每日回响')
                  }
                  onClick={() => (echoOpen ? leaveEcho() : openEcho())}
                >
                  {echoOpen ? (
                    <Library size={23} />
                  ) : (
                    <span className="echo-toggle-label">
                      <Radio size={17} /> {tr('回响')}
                    </span>
                  )}
                  {!echoOpen && echoModel.unread > 0 && <i className="echo-dot" />}
                </button>
                <button
                  className="icon profile-button"
                  aria-label={tr('设置')}
                  onClick={() => setSheet('settings')}
                >
                  <UserCircle size={24} />
                </button>
              </div>
            </header>
            <div className="workspace-content" hidden={globalOpen || echoOpen}>
              {echoReturn.current && (
                <button
                  className="icon"
                  aria-label={tr('返回回响')}
                  onClick={() => {
                    echoReturn.current = false;
                    setSelected(null);
                    openEcho();
                  }}
                >
                  <ChevronLeft size={21} />
                </button>
              )}
              {error && (
                <div className="alert" role="alert">
                  <CircleAlert size={18} />
                  <span>{error}</span>
                  <button className="icon" aria-label={tr('关闭提示')} onClick={() => setError('')}>
                    <X size={17} />
                  </button>
                </div>
              )}
              {notice && (
                <div className="alert notice" role="status">
                  <CircleAlert size={18} />
                  <span>{notice}</span>
                  <button
                    className="icon"
                    aria-label={tr('关闭提示')}
                    onClick={() => setNotice('')}
                  >
                    <X size={17} />
                  </button>
                </div>
              )}
              {!detail && unresolvedAudio.length > 0 && (
                <details className="recovery-list">
                  <summary>{tr('待确认的本机原音')}</summary>
                  <p>{tr('以下原音尚未确认云端保存，可重试同步或下载保留。')}</p>
                  {unresolvedAudio.map((item) => (
                    <div key={item.key}>
                      <span className="recovery-item-main">
                        <span title={item.title}>
                          {item.title}
                          {item.incomplete ? tr(' · 仅可用片段') : ''}
                        </span>
                        <small role="status">
                          {
                            (
                              {
                                checking: tr('核对云端中'),
                                pending: tr('云端保存未确认'),
                                uploading: tr('正在同步'),
                                failed: tr('未确认，可重试'),
                                saved: tr('已同步，本地保留'),
                              } as const
                            )[audioRecoveryStates[item.key] || 'checking']
                          }
                        </small>
                      </span>
                      <button
                        className="text-button"
                        disabled={
                          recovering ||
                          item.incomplete ||
                          audioRecoveryStates[item.key] === 'checking' ||
                          audioRecoveryStates[item.key] === 'saved'
                        }
                        onClick={() => void recover(item)}
                      >
                        {audioRecoveryStates[item.key] === 'saved'
                          ? tr('已同步')
                          : audioRecoveryStates[item.key] === 'failed'
                            ? tr('重试')
                            : tr('同步原音')}
                      </button>
                      <button
                        className="text-button"
                        onClick={() =>
                          downloadBlob(
                            item.audio,
                            audioFilename(
                              item.title,
                              item.recordingId,
                              item.createdAt,
                              item.audio.type || 'audio/wav',
                            ),
                          )
                        }
                      >
                        {tr('下载')}
                      </button>
                    </div>
                  ))}
                </details>
              )}
              {!detail ? (
                <>
                  <div className="page-heading ios-desktop-heading">
                    <div>
                      <h1>{tr('臻藏')}</h1>
                      <p className="subtitle">{tr('拾起点滴，臻藏所思。')}</p>
                    </div>
                  </div>
                  <div className="ios-shortcuts">
                    <button onClick={() => setImportOpen(true)}>
                      <Upload size={24} />
                      <span>
                        <strong>{tr('导入')}</strong>
                        <small>{tr('音频、文本与文件')}</small>
                      </span>
                    </button>
                    {installation.live_asr || installation.file_asr ? (
                      <button onClick={() => openHotwords()}>
                        <Type size={25} />
                        <span>
                          <strong>{tr('识别热词')}</strong>
                          <small>{tr('人名与专有词')}</small>
                        </span>
                      </button>
                    ) : (
                      <button onClick={() => setSheet('providers')}>
                        <ServiceKey size={23} />
                        <span>
                          <strong>{tr('模型与服务')}</strong>
                          <small>{installation.ai ? tr('管理密钥') : tr('本地摘录模式')}</small>
                        </span>
                      </button>
                    )}
                    {
                      <button
                        disabled={!globalReady && !globalUnavailable}
                        className="mobile-chat-shortcut"
                        aria-label={installation.ai ? tr('问问 Glean') : tr('搜索原文')}
                        onClick={() => (globalReady ? openGlobal() : refreshGlobal())}
                      >
                        <MessageCircle size={24} />
                        <span>
                          <strong>{installation.ai ? tr('问问 Glean') : tr('搜索原文')}</strong>
                          <small>{installation.ai ? tr('跨纪要提问') : tr('定位关键词')}</small>
                        </span>
                      </button>
                    }
                  </div>
                  <section className="library">
                    <div className="section-heading">
                      {selectionMode ? (
                        <div className="record-selection-tools">
                          <strong className="record-selection-count" aria-live="polite">
                            <span>{selectedIds.size ? tr('已选') : tr('选择录音')}</span>
                            <span>{selectedIds.size ? tr('{0}项', selectedIds.size) : ''}</span>
                          </strong>
                          <button
                            className="text-button selection-toggle"
                            disabled={!selectableIds.length}
                            aria-pressed={allLoadedSelected}
                            title={tr('仅切换已加载且可选择的录音')}
                            onClick={() =>
                              setSelectedIds((previous) =>
                                toggleSelectionRange(previous, selectableIds),
                              )
                            }
                          >
                            <Check size={15} aria-hidden="true" />
                            <span>{allLoadedSelected ? tr('取消全选') : tr('全选')}</span>
                          </button>
                          <button
                            className="text-button record-selection-cancel"
                            onClick={() => {
                              setSelectionMode(false);
                              setSelectedIds(new Set());
                              setDeleteFailures([]);
                            }}
                          >
                            {tr('取消')}
                          </button>
                        </div>
                      ) : (
                        <>
                          <div>
                            <h2>
                              <button
                                className="folder-current"
                                title={
                                  folder === 'all'
                                    ? tr('全部')
                                    : folder === 'unfiled'
                                      ? tr('未分类')
                                      : folders?.items.find((item) => item.id === folder)?.name ||
                                        tr('文件夹')
                                }
                                aria-label={tr('选择录音文件夹')}
                                aria-busy={organization.active}
                                onClick={() => setSheet('folders')}
                              >
                                {organization.active ? (
                                  <LoaderCircle size={18} className="spin" />
                                ) : (
                                  <FolderOpen size={18} />
                                )}
                                <span>
                                  {folder === 'all'
                                    ? tr('全部')
                                    : folder === 'unfiled'
                                      ? tr('未分类')
                                      : folders?.items.find((item) => item.id === folder)?.name ||
                                        tr('文件夹')}
                                </span>
                                <ChevronDown size={12} />
                              </button>
                            </h2>
                          </div>
                          <div className="library-tools">
                            <label className="search">
                              <Search size={17} />
                              <input
                                value={query}
                                onChange={(e) => setQuery(e.target.value)}
                                placeholder={tr('搜索')}
                                aria-label={tr('搜索录音标题')}
                                maxLength={200}
                              />
                              {query && (
                                <button
                                  className="icon"
                                  aria-label={tr('清空搜索')}
                                  onClick={() => setQuery('')}
                                >
                                  <X size={15} />
                                </button>
                              )}
                            </label>
                            <button
                              className="icon desktop-list-refresh"
                              aria-label={tr('刷新录音列表')}
                              title={tr('刷新录音列表')}
                              disabled={loading}
                              onClick={() => {
                                void load();
                                refreshFolders();
                              }}
                            >
                              <RefreshCw size={18} className={loading ? 'spin' : ''} />
                            </button>
                            <button
                              className="icon record-multiselect"
                              aria-label={tr('多选录音')}
                              title={tr('多选录音')}
                              onClick={() => setSelectionMode(true)}
                            >
                              <ListChecks size={19} />
                            </button>
                          </div>
                        </>
                      )}
                    </div>
                    <PullToRefresh
                      disabled={loading}
                      refresh={async () => {
                        if ((await load(false, true)) === false) throw new Error(tr('刷新失败'));
                      }}
                    >
                      {loading && !records.length ? (
                        <div className="empty">
                          <LoaderCircle className="spin" />
                          <h3>{tr('正在读取录音')}</h3>
                        </div>
                      ) : !visible.length ? (
                        <div className="empty">
                          <span className="empty-icon">
                            <AudioLines size={40} />
                          </span>
                          <h3>{query ? tr('没有找到这段声音') : tr('从一句话，回到当时。')}</h3>
                          <p>
                            {query
                              ? tr('试试其他录音标题')
                              : tr(
                                  '试试这段 21 秒的合成语音和双语字幕。找出发布延期的原因，点一句就能回听。',
                                )}
                          </p>
                          {!query && (
                            <CaptionImport
                              sample
                              folderId={
                                folder !== 'all' && folder !== 'unfiled' ? folder : undefined
                              }
                              onError={handleError}
                              imported={(record) => {
                                void load();
                                refreshFolders();
                                open(record);
                              }}
                            />
                          )}
                        </div>
                      ) : (
                        <div className="record-groups">
                          {groups.map((group) => (
                            <section key={group}>
                              <div className="date-label">{group}</div>
                              {visible
                                .filter((r) => dayLabel(r.created_at) === group)
                                .map((record) => (
                                  <SwipeRow
                                    key={record.recording_id}
                                    id={'recording:' + record.recording_id}
                                    label={record.title}
                                    remove={() => void trashRecordings([record])}
                                    disabled={
                                      selectionMode ||
                                      protectedRecording(record) ||
                                      deletingIds.has(record.recording_id)
                                    }
                                    hideDelete={selectionMode}
                                    className={
                                      selectedIds.has(record.recording_id) ? 'is-selected' : ''
                                    }
                                  >
                                    <div className="record-select-shell">
                                      {selectionMode && (
                                        <label className="record-select-checkbox">
                                          <input
                                            type="checkbox"
                                            aria-label={tr('选择 ') + record.title}
                                            checked={selectedIds.has(record.recording_id)}
                                            disabled={protectedRecording(record)}
                                            onChange={() => toggleSelected(record.recording_id)}
                                          />
                                        </label>
                                      )}
                                      <button
                                        className="record-row ios-record-card"
                                        onClick={() =>
                                          selectionMode
                                            ? toggleSelected(record.recording_id)
                                            : void open(record)
                                        }
                                        disabled={selectionMode && protectedRecording(record)}
                                      >
                                        <span className="ios-record-title">
                                          <span
                                            className="record-icon"
                                            style={
                                              selectionMode ? { visibility: 'hidden' } : undefined
                                            }
                                          >
                                            <AudioLines size={17} />
                                          </span>
                                          <strong>{record.title || tr('未命名录音')}</strong>
                                        </span>
                                        <span className="ios-record-summary">
                                          {record.summary ||
                                            (record.title_status === 'failed'
                                              ? tr('摘要生成失败，点击查看录音')
                                              : record.title_status === 'ready'
                                                ? tr('暂无摘要')
                                                : record.status === 'completed'
                                                  ? tr('正在整理摘要…')
                                                  : statusNames[record.status] || tr('等待转写'))}
                                        </span>
                                        <span className="ios-record-footer">
                                          <span>
                                            <span className="record-source-tag">
                                              {sourceLabel(record.source_type)}
                                            </span>
                                            {isTextMaterial(record) ? (
                                              materialLength(record)
                                            ) : (
                                              <>
                                                <AudioLines size={12} />
                                                {clock((record.duration_ms || 0) / 1000)}
                                              </>
                                            )}
                                            <small>{dateTime(record.created_at)}</small>
                                          </span>
                                          <StatusPill
                                            record={record}
                                            activePhase={
                                              live?.id === record.recording_id
                                                ? live.phase
                                                : undefined
                                            }
                                          />
                                        </span>
                                      </button>
                                    </div>
                                  </SwipeRow>
                                ))}
                            </section>
                          ))}
                        </div>
                      )}
                      {cursor && (
                        <div ref={sentinel} className="load-more">
                          <button
                            className="text-button"
                            disabled={loading}
                            onClick={() => void load(true)}
                          >
                            {loading
                              ? tr('正在加载…')
                              : pageError
                                ? tr('加载失败，点击重试')
                                : tr('向下滚动加载更多')}
                          </button>
                        </div>
                      )}
                      {!cursor && records.length > 0 && (
                        <p className="library-end">{tr('已显示全部录音')}</p>
                      )}
                    </PullToRefresh>
                  </section>
                  <p className="workspace-footer">
                    <ShieldCheck size={13} />
                    {tr('录音与文字按账户保存 · 拾臻')}
                  </p>
                  <BackToTop />
                  {active(live) && (
                    <button
                      className={`active-recording-pill ${live?.phase}`}
                      aria-label={tr('返回正在进行的录音')}
                      onClick={() => setMinimized(false)}
                    >
                      <span className="recording-status-dot" />
                      <span>
                        {live?.phase === 'paused'
                          ? tr('已暂停')
                          : live?.phase === 'preparing'
                            ? tr('正在连接')
                            : live?.phase === 'finishing'
                              ? tr('正在保存')
                              : tr('录音中')}
                      </span>
                      <time>{clock(live?.seconds || 0)}</time>
                      <ChevronRight size={12} />
                    </button>
                  )}
                  <button
                    className={`floating-mic ${active(live) ? 'has-active-recording' : ''} ${live?.phase || ''}`}
                    onPointerDown={(event) => {
                      held.current = false;
                      if (active(live) || event.button !== 0) return;
                      holdTimer.current = setTimeout(() => {
                        held.current = true;
                        setCaptureSheet(true);
                      }, 450);
                    }}
                    onPointerUp={() => clearTimeout(holdTimer.current)}
                    onPointerCancel={() => clearTimeout(holdTimer.current)}
                    onPointerLeave={() => clearTimeout(holdTimer.current)}
                    onContextMenu={(event) => {
                      if (held.current) event.preventDefault();
                    }}
                    onKeyDown={(event) => {
                      if (
                        !active(live) &&
                        (event.key === 'ContextMenu' || (event.key === 'F10' && event.shiftKey))
                      ) {
                        event.preventDefault();
                        setCaptureSheet(true);
                      }
                    }}
                    onClick={() => {
                      if (held.current) {
                        held.current = false;
                        return;
                      }
                      active(live)
                        ? (() => {
                            if (echoOpen) {
                              echoScroll.current = window.scrollY;
                              setEchoOpen(false);
                            }
                            setMinimized(false);
                          })()
                        : (() => {
                            if (echoOpen) setEchoOpen(false);
                            start();
                          })();
                    }}
                    aria-label={active(live) ? tr('返回当前录音') : tr('新建录音')}
                    title={
                      active(live)
                        ? tr('返回当前录音')
                        : tr('开始{0}录音；长按选择模式', captureLabels[captureMode])
                    }
                  >
                    {active(live) ? (
                      <>
                        <AudioLines size={26} />
                        <span className="recording-status-dot" />
                        <small>
                          {live?.phase === 'paused'
                            ? tr('已暂停')
                            : live?.phase === 'preparing'
                              ? tr('连接中')
                              : live?.phase === 'finishing'
                                ? tr('保存中')
                                : tr('录音中')}
                        </small>
                      </>
                    ) : (
                      <CaptureIcon mode={captureMode} size={29} />
                    )}
                  </button>
                </>
              ) : (
                <>
                  <div className="detail-header">
                    <div className="detail-toolbar-slot">
                      <div className="detail-nav ios-detail-toolbar">
                        <button
                          className="icon"
                          aria-label={tr('返回录音库')}
                          disabled={active(live)}
                          onClick={back}
                        >
                          <ChevronLeft size={21} />
                        </button>
                        <div>
                          <button
                            className="icon"
                            aria-label={tr('搜索文本稿内容')}
                            onClick={() => {
                              setDetailSearch(!detailSearch);
                              setSearchText('');
                            }}
                          >
                            <Search size={20} />
                          </button>
                          <button
                            className="icon"
                            aria-label={tr('编辑录音')}
                            disabled={active(live) || detailUnavailable}
                            onClick={() => setEditor('text')}
                          >
                            <Pencil size={20} />
                          </button>
                          <RecordingShareMenu
                            key={selected?.recording_id}
                            recordingId={
                              textMaterial && !detailUnavailable
                                ? selected?.recording_id
                                : undefined
                            }
                            transcriptAvailable={!!(selected?.edited_text ?? snapshot?.text)}
                            onTranscript={() => void shareRecording()}
                            onShare={(title, text) => void shareContent(title, text)}
                          />
                          <button
                            className="icon"
                            aria-label={tr('移动资料')}
                            disabled={active(live) || detailUnavailable}
                            onClick={() => {
                              refreshFolders();
                              setSheet('move');
                            }}
                          >
                            <FolderOpen size={20} />
                          </button>
                          <DetailMoreMenu>
                            <button
                              disabled={active(live) || detailUnavailable}
                              onClick={(event) => {
                                event.currentTarget.closest('details')?.removeAttribute('open');
                                setEditor('title');
                              }}
                            >
                              <Pencil size={16} />
                              {tr('重命名')}
                            </button>
                            {localOriginal && !active(live) && (
                              <button
                                onClick={() =>
                                  downloadBlob(
                                    localOriginal.audio,
                                    audioFilename(
                                      detail.title,
                                      localOriginal.recordingId,
                                      localOriginal.createdAt,
                                      localOriginal.audio.type || 'audio/wav',
                                    ),
                                  )
                                }
                              >
                                <Download size={16} />
                                {localOriginal.incomplete
                                  ? tr('下载本机原音片段')
                                  : tr('下载本机原音')}
                              </button>
                            )}
                            {audioUrl && (
                              <button
                                onClick={async (event) => {
                                  const button = event.currentTarget;
                                  button.disabled = true;
                                  const generation = epoch.current;
                                  try {
                                    const response = await fetch(audioUrl, {
                                      credentials: 'same-origin',
                                      signal: AbortSignal.timeout(120000),
                                    });
                                    if (!response.ok)
                                      throw new ApiError(
                                        response.status,
                                        tr('音频下载失败，请重试'),
                                      );
                                    const blob = await response.blob();
                                    if (generation === epoch.current)
                                      downloadBlob(
                                        blob,
                                        audioFilename(
                                          detail.title,
                                          selected?.recording_id || live?.id || '',
                                          selected ? selected.created_at * 1000 : Date.now(),
                                          blob.type || 'audio/wav',
                                        ),
                                      );
                                  } catch (e) {
                                    if (generation === epoch.current) handleError(e);
                                  } finally {
                                    button.disabled = false;
                                  }
                                }}
                              >
                                <Download size={16} />
                                {tr('导出音频')}
                              </button>
                            )}
                            <TranscriptCopyButton
                              title={detail.title}
                              snapshot={snapshot || null}
                              plainText={
                                hasEdited && showEdited ? selected!.edited_text! : undefined
                              }
                              disabled={active(live) || detailUnavailable}
                              onExport={downloadText}
                            />
                            <button
                              disabled={
                                detailUnavailable ||
                                (!!selected && protectedRecording(selected)) ||
                                (!!selected && deletingIds.has(selected.recording_id))
                              }
                              onClick={(event) => {
                                event.currentTarget.closest('details')?.removeAttribute('open');
                                if (selected) void trashRecordings([selected]);
                              }}
                            >
                              <Trash2 size={16} />
                              {tr('删除资料')}
                            </button>
                          </DetailMoreMenu>
                          <button
                            className="icon ai-toolbar"
                            disabled={active(live)}
                            aria-label={installation.ai ? tr('AI纪要和Chat') : tr('摘录和搜索')}
                            onClick={() => {
                              window.dispatchEvent(
                                new CustomEvent('glean:open-minutes', {
                                  detail: live?.id || selected?.recording_id,
                                }),
                              );
                            }}
                          >
                            <Sparkles size={23} />
                            <AIStatusDot />
                          </button>
                        </div>
                      </div>
                    </div>
                    {detailSearch && (
                      <div className="detail-search">
                        <Search size={17} />
                        <input
                          aria-label={tr('搜索当前文本稿')}
                          placeholder={tr('搜索当前文本稿')}
                          value={searchText}
                          onChange={(e) => {
                            setSearchText(e.target.value);
                            setSearchNext(0);
                          }}
                        />
                        <button
                          className="icon"
                          aria-label={tr('下一个匹配')}
                          onClick={() => setSearchNext((value) => value + 1)}
                          disabled={!searchText}
                        >
                          <ChevronDown size={18} />
                        </button>
                        <button
                          className="icon"
                          aria-label={tr('关闭文本稿搜索')}
                          onClick={() => {
                            setDetailSearch(false);
                            setSearchText('');
                          }}
                        >
                          <X size={18} />
                        </button>
                      </div>
                    )}
                    <div className="detail-heading">
                      <div>
                        <p className="eyebrow">
                          {live
                            ? live.recordOnly
                              ? 'AUDIO ONLY'
                              : 'LIVE TRANSCRIPTION'
                            : sourceLabel(selected?.source_type)}
                        </p>
                        <h1 title={detail.title || tr('未命名录音')}>
                          {detail.title || tr('未命名录音')}
                        </h1>
                        <p className="subtitle">
                          {live
                            ? mixedPreparation
                              ? tr('两路声音就绪后开始录音')
                              : live.recordOnly
                                ? tr('只录音，不自动转写')
                                : tr('专注表达，文字正在跟上你的声音')
                            : Number.isFinite(selected!.created_at)
                              ? dateTime(selected!.created_at)
                              : detailUnavailable
                                ? tr('正在读取录音时间…')
                                : tr('录音时间未提供')}
                        </p>
                      </div>
                      {!active(live) && (detailState || snapshot?.text) && (
                        <TranscriptCopyButton
                          title={detail.title}
                          key={`${user.id || user.username}:${live?.id || selected?.recording_id}`}
                          snapshot={snapshot || null}
                          plainText={hasEdited && showEdited ? selected!.edited_text! : undefined}
                          disabled={detailUnavailable}
                        />
                      )}
                    </div>
                    {!live && selected?.source_url && /^https?:\/\//.test(selected.source_url) && (
                      <p className="recording-source-link">
                        <a href={selected.source_url} target="_blank" rel="noopener noreferrer">
                          {tr('查看来源链接')}
                        </a>
                      </p>
                    )}
                    {live?.folderName && (
                      <p className="recording-folder-target">
                        <Folder size={13} />
                        {tr('存入：')}
                        {live.folderName} {tr('· 手动归档')}
                      </p>
                    )}
                    {live && (
                      <div className="recording-status">
                        <span className={`status-dot ${live.phase}`} />
                        <strong>
                          {live.asrState === 'interrupted'
                            ? active(live)
                              ? live.phase === 'paused'
                                ? tr('已暂停 · 识别中断')
                                : tr('录音中 · 识别中断')
                              : tr('识别已中断 · 原音保留')
                            : live.asrState === 'delayed'
                              ? tr('录音中 · 发送延迟')
                              : live.asrState === 'waiting'
                                ? tr('等待最终结果')
                                : phaseLabel(live.phase, live.recordOnly)}
                        </strong>
                        <span>
                          {live.synced ? (
                            <>
                              <CloudUpload size={15} />
                              {live.captureDrain === 'unconfirmed'
                                ? tr('已交付原音已同步')
                                : tr('原音已同步')}
                            </>
                          ) : live.syncing ? (
                            <>
                              <LoaderCircle size={15} className="spin" />
                              {live.audioSyncStage === 'uploading'
                                ? tr('补传原音')
                                : tr('确认原音保存')}
                            </>
                          ) : live.asrState === 'interrupted' ? (
                            tr('原音本机保存中')
                          ) : mixedPreparation ? (
                            tr('等待声音来源')
                          ) : !live.id && live.phase === 'error' ? (
                            tr('未开始录音')
                          ) : live.recordOnly ? (
                            tr('原音本机保存中')
                          ) : (
                            tr('实时文字自动保存')
                          )}
                        </span>
                      </div>
                    )}
                  </div>
                  {live?.completionNotice && (
                    <div className="alert notice" role="status">
                      <span>{live.completionNotice}</span>
                      {live.phase === 'recording' && live.asrState === 'interrupted' && (
                        <button
                          className="text-button"
                          onClick={() => session.current?.retryRealtime()}
                        >
                          {tr('重试实时连接')}
                        </button>
                      )}
                      {live.recoveryState === 'failed' && (
                        <button
                          className="text-button"
                          onClick={() => void session.current?.completeInterrupted()}
                        >
                          {tr('重试保存原音')}
                        </button>
                      )}
                    </div>
                  )}
                  {live?.audioSyncError && (
                    <div className="alert" role="alert">
                      <CircleAlert size={18} />
                      <span>{live.audioSyncError}</span>
                    </div>
                  )}
                  {live?.captureWarning && (
                    <div className="alert notice" role="status">
                      <span>{live.captureWarning}</span>
                      <button
                        className="text-button"
                        onClick={() => void session.current?.cancelCaptureWait()}
                      >
                        {tr('结束等待并保存原音')}
                      </button>
                    </div>
                  )}
                  {live?.error && (
                    <div className="alert" role="alert">
                      <CircleAlert size={18} />
                      <span>{live.error}</span>
                      {live.phase === 'recording' &&
                        live.asrState === 'interrupted' &&
                        !live.completionNotice && (
                          <button
                            className="text-button"
                            onClick={() => session.current?.retryRealtime()}
                          >
                            {tr('重试实时连接')}
                          </button>
                        )}
                      {live.phase === 'finishing' && live.asrState === 'waiting' && (
                        <button
                          className="text-button"
                          onClick={() => void session.current?.endWaiting()}
                        >
                          {tr('结束等待并保存原音')}
                        </button>
                      )}
                      {live.folderName && !live.audio && (
                        <button className="text-button" onClick={() => start(undefined, true)}>
                          {tr('改为未分类重试')}
                        </button>
                      )}
                    </div>
                  )}
                  {!detailState && fileDetailNotice && (
                    <div className="summary-banner">{fileDetailNotice}</div>
                  )}
                  {importProgress && (
                    <div className="file-progress">
                      <div>
                        <FileAudio size={23} />
                        <span>
                          <strong>
                            {
                              (
                                {
                                  preparing: tr('正在读取本机原音'),
                                  checking: tr('正在确认云端原音'),
                                  saving: tr('正在确认原音保存'),
                                  uploading: tr('正在上传原音'),
                                  queued: tr('等待文件识别'),
                                  submitting: tr('正在提交识别'),
                                  processing: tr('正在识别文件'),
                                  completed: tr('文件识别完成'),
                                  failed: tr('导入需要处理'),
                                } as Record<string, string>
                              )[importProgress.phase]
                            }
                          </strong>
                          <small>
                            {importProgress.phase === 'uploading'
                              ? importProgress.progress > 0
                                ? `${Math.round(importProgress.progress * 100)}%`
                                : tr('正在连接上传…')
                              : ['preparing', 'checking', 'saving'].includes(importProgress.phase)
                                ? tr('本机副本保留，请稍候')
                                : tr('音频上传后由云端异步识别，页面可返回列表')}
                          </small>
                        </span>
                        {importProgress.phase === 'failed' && (
                          <button
                            className="button light"
                            onClick={() => void importer.current?.start()}
                          >
                            <RefreshCw size={14} />
                            {tr('重试')}
                          </button>
                        )}
                      </div>
                      {['preparing', 'checking', 'uploading', 'saving', 'submitting'].includes(
                        importProgress.phase,
                      ) && (
                        <progress
                          max={1}
                          value={
                            importProgress.phase === 'uploading'
                              ? importProgress.progress
                              : importProgress.phase === 'saving'
                                ? 1
                                : undefined
                          }
                        />
                      )}
                      {importProgress.error && <p role="alert">{importProgress.error}</p>}
                    </div>
                  )}
                  <div className={active(live) ? 'detail-grid live-detail-grid' : 'detail-grid'}>
                    {active(live) ? (
                      transcriptPanel
                    ) : live?.id || selected?.recording_id ? (
                      <Insights
                        preserveTranscriptPosition={!!live?.id}
                        createdAt={selected?.created_at}
                        sourceStatus={live?.phase || selected?.status}
                        key={
                          live?.id ||
                          `${selected?.recording_id}:${detailEntry?.sequence ?? 'native'}`
                        }
                        detailLoading={detailState?.phase === 'loading'}
                        detailError={detailState?.phase === 'error' ? detailState.error : undefined}
                        retryRead={() => {
                          if (selected) void readDetail(selected);
                        }}
                        autoOpenReady={
                          !!detailEntry?.autoMinutes &&
                          detailEntry.id === selected?.recording_id &&
                          detailState?.phase === 'ready' &&
                          selected.status === 'completed' &&
                          selected.summary_status === 'ready'
                        }
                        recordingId={live?.id || selected!.recording_id}
                        initialReady={
                          detailEntry && detailEntry.id === selected?.recording_id
                            ? detailEntry.initialMinutes
                            : !detailState && selected?.summary_status === 'ready'
                        }
                        final={snapshot?.is_final === true || selected?.status === 'completed'}
                        chat={() =>
                          setChat({
                            recordingId: live?.id || selected?.recording_id,
                          })
                        }
                        onError={handleError}
                        onTitle={(title) => {
                          if (live) session.current?.setTitle(title);
                          else
                            setSelected((previous) =>
                              previous && previous.recording_id === selected?.recording_id
                                ? { ...previous, title }
                                : previous,
                            );
                        }}
                        transcript={transcriptPanel}
                      />
                    ) : (
                      transcriptPanel
                    )}
                    {!active(live) && !textMaterial && (
                      <aside className="record-info">
                        <Headphones size={26} />
                        <h3>{tr('声音有迹可循')}</h3>
                        <p>{tr('保留每句话的说话人与时间。结束后，点击词句即可回到那一刻。')}</p>
                        <div>
                          <span>{tr('文字来源')}</span>
                          <strong>
                            {snapshot?.final_source === 'captions'
                              ? tr('使用字幕')
                              : selected?.status === 'file_uploaded'
                                ? tr('仅音频')
                                : snapshot?.final_source === 'file'
                                  ? tr('原音文件补全转写')
                                  : tr('语音实时转写')}
                          </strong>
                        </div>
                        <div>
                          <span>{tr('说话人')}</span>
                          <strong>
                            {new Set(
                              snapshot?.utterances
                                ?.map((u) => u.speaker_id)
                                .filter((v) => v !== null),
                            ).size || tr('等待识别')}
                          </strong>
                        </div>
                        <div>
                          <span>{tr('音频时长')}</span>
                          <strong>{clock(live?.seconds || durationOf(snapshot))}</strong>
                        </div>
                        {live && (
                          <small>
                            {tr('录音时请保持本页面在前台。切后台或锁屏可能中断麦克风。')}
                          </small>
                        )}
                      </aside>
                    )}
                  </div>
                  {live && active(live) ? (
                    <div
                      className={'recorder-bar' + (live.mode === 'mix' ? ' recorder-mix' : '')}
                      data-phase={live.phase}
                    >
                      <div className="recorder-time">
                        <span className={`status-dot ${live.phase}`} />
                        <strong data-long={live.seconds >= 360000}>{clock(live.seconds)}</strong>
                        <small>
                          {live.progress === null
                            ? live.asrState === 'interrupted'
                              ? active(live)
                                ? live.phase === 'paused'
                                  ? tr('已暂停 · 识别中断')
                                  : tr('录音中 · 识别中断')
                                : tr('识别已中断 · 原音保留')
                              : live.asrState === 'delayed'
                                ? tr('录音中 · 发送延迟')
                                : live.mode === 'mix'
                                  ? live.phase === 'preparing'
                                    ? tr('准备录音')
                                    : live.phase === 'paused'
                                      ? tr('已暂停')
                                      : tr('录音中')
                                  : captureLabels[live.mode || 'mic']
                            : tr('导入 {0}%', Math.round(live.progress * 100))}
                        </small>
                      </div>
                      <div className="level-meter" aria-label={tr('输入音量')}>
                        <VoiceWaveform
                          wave={live.wave || silentWave}
                          recording={live.phase === 'recording'}
                          processing={false}
                        />
                      </div>
                      {mixedPreparation ? (
                        <MixedCaptureControls
                          stage={mixedPreparation}
                          share={() => session.current?.shareMixedCapture()}
                          cancel={cancelRecordingPreparation}
                        />
                      ) : live.mode === 'mix' ? (
                        <RecordingSources
                          phase={live.phase}
                          muted={live.sourceMuted}
                          levels={live.sourceLevels}
                          toggle={(index) => session.current?.toggleSourceMute(index)}
                        />
                      ) : (
                        live.mode === 'system' && (
                          <div className="capture-live-sources" aria-label={tr('声音来源电平')}>
                            {[tr('本机')].map((label, index) => (
                              <span key={label}>
                                {label}
                                <span
                                  className="capture-source-level"
                                  role="meter"
                                  aria-label={label + tr('输入音量')}
                                  aria-valuemin={0}
                                  aria-valuemax={1}
                                  aria-valuenow={live.sourceLevels?.[index] || 0}
                                >
                                  <i
                                    style={{
                                      transform: `scaleX(${Math.max(0, Math.min(1, live.sourceLevels?.[index] || 0))})`,
                                    }}
                                  />
                                </span>
                              </span>
                            ))}
                            <small>
                              {live.phase === 'paused'
                                ? tr('已暂停送音 · 仍在共享')
                                : (live.sourceLevels?.[0] || 0) < 0.005
                                  ? tr('共享已连接 · 暂未检测到声音')
                                  : tr('共享音频已连接')}
                              {live.surface
                                ? ' · ' +
                                  ({
                                    browser: tr('标签页'),
                                    window: tr('窗口'),
                                    monitor: tr('屏幕'),
                                  }[live.surface] || tr('共享来源'))
                                : ''}
                            </small>
                          </div>
                        )
                      )}
                      <div className="recorder-controls">
                        <button
                          className="icon recorder-more"
                          aria-label={tr('录音更多')}
                          onClick={() => setSheet('recording')}
                        >
                          <MoreHorizontal size={21} />
                        </button>
                        <button
                          className="icon recorder-minimize"
                          aria-label={tr('收起录音')}
                          onClick={() => setMinimized(true)}
                        >
                          <Minimize2 size={19} />
                        </button>
                        <button
                          className="button light recorder-pause"
                          aria-label={
                            live.phase === 'preparing'
                              ? tr('取消')
                              : live.phase === 'paused'
                                ? tr('继续')
                                : tr('暂停')
                          }
                          disabled={
                            !!mixedPreparation ||
                            !['preparing', 'recording', 'paused'].includes(live.phase)
                          }
                          onClick={() => {
                            if (live.phase === 'preparing') cancelRecordingPreparation();
                            else session.current?.togglePause();
                          }}
                        >
                          {live.phase === 'preparing' ? (
                            <X size={18} />
                          ) : live.phase === 'paused' ? (
                            <Play
                              size={18}
                              className="recorder-play-icon"
                              fill="currentColor"
                              strokeWidth={0}
                            />
                          ) : (
                            <Pause
                              size={18}
                              className="recorder-pause-icon"
                              fill="currentColor"
                              strokeWidth={0}
                            />
                          )}
                        </button>
                        <button
                          className="button recorder-finish"
                          aria-label={tr('结束并保存')}
                          disabled={!['recording', 'paused'].includes(live.phase)}
                          onClick={() => session.current?.finish()}
                        >
                          {live.phase === 'finishing' ||
                          (live.phase === 'preparing' && !mixedPreparation) ? (
                            <LoaderCircle className="spin" size={17} />
                          ) : (
                            <Square size={16} fill="currentColor" />
                          )}
                          <span>{live.phase === 'finishing' ? tr('保存中') : tr('结束')}</span>
                        </button>
                      </div>
                    </div>
                  ) : textMaterial ? null : (
                    <div className="playback-bar">
                      {detailUnavailable && !audioKnown ? (
                        <DetailAudioLoading failed={detailState?.phase === 'error'} />
                      ) : audioUrl ? (
                        <Player
                          player={player}
                          url={audioUrl}
                          title={detail.title}
                          unsynced={!!live && !live.synced}
                          syncing={live?.syncing}
                          retry={() => void session.current?.syncAudio()}
                        />
                      ) : (
                        <div className="no-audio">
                          <Headphones size={20} />
                          {live?.phase === 'error'
                            ? tr('未采集到可回放音频')
                            : tr('这条录音暂无已保存原音')}
                        </div>
                      )}
                    </div>
                  )}
                  {!active(live) && (!live || !!live.id) && (
                    <p className="detail-help">
                      <Check size={14} />
                      {detailUnavailable
                        ? detailState?.phase === 'error'
                          ? tr('详情读取未完成，可在文本稿内重试')
                          : tr('文本稿正在读取，尚未确认详情')
                        : snapshot?.is_final
                          ? tr('最终文字已保存')
                          : selected?.status === 'file_uploaded'
                            ? tr('原音已保存')
                            : tr('当前快照已保存，可返回列表刷新')}
                      {audioUrl && !!snapshot?.utterances?.length && (
                        <>
                          <span>·</span>
                          {tr('点击词句定位回放')}
                        </>
                      )}
                    </p>
                  )}
                </>
              )}
            </div>
            {importOpen && (
              <ImportSheet
                key={`import:${historyOwner}`}
                folderId={folder !== 'all' && folder !== 'unfiled' ? folder : undefined}
                close={() => setImportOpen(false)}
                audio={() => {
                  setImportOpen(false);
                  input.current?.click();
                }}
                imported={(record) => {
                  setImportOpen(false);
                  void load();
                  refreshFolders();
                  void open(record);
                }}
                onError={handleError}
              />
            )}{' '}
            {captureSheet && (
              <CaptureModeSheet
                mode={captureMode}
                choose={setCaptureMode}
                close={closeCaptureSheet}
                start={() => {
                  setCaptureSheet(false);
                  start();
                }}
              />
            )}
            {sheet === 'folders' && (
              <FolderSheet
                run={organization.run}
                checking={organization.checking}
                refreshOrganization={organization.refresh}
                onRun={organization.accept}
                data={folders}
                current={folder}
                choose={chooseFolder}
                close={() => setSheet(null)}
                refresh={refreshFolders}
                onError={handleError}
              />
            )}{' '}
            {sheet === 'move' && (selected?.recording_id || live?.id) && (
              <MoveSheet
                currentFolder={selected?.folder_id}
                recordingId={selected?.recording_id || live!.id!}
                data={folders}
                close={() => setSheet(null)}
                saved={(record) => {
                  setSheet(null);
                  setSelected((previous) =>
                    previous?.recording_id === record.recording_id
                      ? { ...previous, ...record }
                      : previous,
                  );
                  refreshFolders();
                  void load();
                }}
              />
            )}
            {editor && selected?.recording_id && snapshot?.rich_document && (
              <RichEditor
                id={selected.recording_id}
                title={detail?.title || ''}
                initial={snapshot.rich_document}
                close={() => setEditor(null)}
                saved={() => void editedSaved()}
              />
            )}{' '}
            {editor && !snapshot?.rich_document && (selected?.recording_id || live?.id) && (
              <Editor
                id={selected?.recording_id || live!.id!}
                title={detail?.title || ''}
                text={selected?.edited_text || snapshot?.text || ''}
                kind={editor}
                close={() => setEditor(null)}
                saved={() => void editedSaved()}
              />
            )}
            {sheet === 'recording' && (
              <div className="sheet-backdrop">
                <MobileSheet dismiss={() => setSheet(null)}>
                  <section
                    className="native-sheet"
                    role="dialog"
                    aria-modal="true"
                    aria-label={tr('本次录音')}
                  >
                    <header>
                      <button className="text-button" onClick={() => setSheet(null)}>
                        {tr('关闭')}
                      </button>
                      <h2>{tr('本次录音')}</h2>
                      <span className="sheet-header-space" />
                    </header>
                    <div className="sheet-content">
                      {live?.screenAwake && (
                        <div className="recording-awake-setting">
                          <div>
                            <strong>{tr('录音时保持屏幕常亮')}</strong>
                            <small aria-live="polite">
                              {screenAwakeLabel(live.screenAwake.status)}
                            </small>
                          </div>
                          <button
                            type="button"
                            className="recording-awake-switch"
                            role="switch"
                            aria-label={tr('录音时保持屏幕常亮')}
                            aria-checked={live.screenAwake.enabled}
                            onClick={() =>
                              session.current?.setScreenAwakeEnabled(!live.screenAwake!.enabled)
                            }
                          >
                            <span />
                          </button>
                          <p>{tr('仅在前台录音时生效；系统省电策略可能限制常亮。')}</p>
                        </div>
                      )}
                      <p className="hotword-description">
                        {tr(
                          '原音在当前浏览器暂存，结束后同步到账户。暂停只停止采集，继续沿用当前连接；断线时保留已收到文字和已采集原音，不自动重放。',
                        )}
                      </p>
                      <p className="hotword-description">
                        {tr(
                          '收起页面可以继续站内录音。手机浏览器切后台或锁屏可能中断，请保持前台使用。',
                        )}
                      </p>
                    </div>
                  </section>
                </MobileSheet>
              </div>
            )}
            {(sheet === 'echoSettings' || sheet === 'echoOptions') && (
              <EchoSettings
                value={echoModel.settings}
                saved={(value) => {
                  echoModel.setSettings(value);
                  echoModel.refresh();
                }}
                scopeChanged={() => {
                  echoModel.setDay(null);
                  echoModel.refresh();
                }}
                close={() => setSheet(sheet === 'echoSettings' ? 'settings' : null)}
                onError={handleError}
              />
            )}{' '}
            {(sheet === 'settings' || sheet === 'providers' || sheet === 'echoProvider') && (
              <SettingsSheet
                showProviders={sheet !== 'settings'}
                startWithText={sheet === 'echoProvider'}
                echoEnabled={echoModel.settings?.enabled}
                echoSettings={() => setSheet('echoSettings')}
                onError={handleError}
                user={user}
                close={() => setSheet(null)}
                logout={() => void logout()}
                busy={active(live)}
                hotwords={() => openHotwords(true)}
                changePassword={() => setSheet('password')}
              />
            )}
            {sheet === 'password' && (
              <PasswordSheet close={() => setSheet('settings')} onError={handleError} />
            )}{' '}
            {sheet === 'hotwords' && (
              <HotwordsSheet back={hotwordsFromSettings} close={closeHotwords} />
            )}
            {chatSuspended && chat && sourceNavigation && (
              <button className="return-to-source-chat" onClick={() => setChatSuspended(false)}>
                <ChevronLeft size={16} />
                <span>{tr('返回引用对话')}</span>
                {sourceNavigation.currentVersion !== sourceNavigation.referenceVersion && (
                  <small>
                    {tr('引用v')}
                    {sourceNavigation.referenceVersion} {tr('· 当前')}
                    {sourceNavigation.currentVersion
                      ? 'v' + sourceNavigation.currentVersion
                      : tr('纪要未就绪')}
                  </small>
                )}
              </button>
            )}
            {chat && (
              <Chat
                pageLayout={!!chat.global}
                suspended={chatSuspended}
                onOpenRecording={openSourceRecording}
                key={`${user.id}:${chat.recordingId || 'general'}`}
                recordingId={chat.recordingId}
                globalScope={chat.global ? { type: 'global' } : undefined}
                folders={folders}
                close={() => {
                  if (chat.global) leaveGlobal();
                  else {
                    setChatSuspended(true);
                    setSourceNavigation(null);
                  }
                }}
                onError={handleError}
              />
            )}
            {selectionMode && !globalOpen && !detail && (
              <div
                className="record-batch-bar native-batch-actions"
                role="toolbar"
                aria-label={tr('批量录音操作')}
                data-active={active(live)}
              >
                {deleteFailures.length > 0 && (
                  <details className="record-delete-failures">
                    <summary>
                      {deleteFailures.length} {tr('条未删除')}
                    </summary>
                    <ul>
                      {deleteFailures.map((item) => (
                        <li key={item.id}>
                          <strong>{item.title}</strong>
                          <span>
                            {(
                              {
                                recording_in_progress: tr('录音或上传正在进行'),
                                recording_audio_busy: tr('原音正在保存'),
                                not_found: tr('已不可用'),
                                delete_failed: tr('删除失败，请重试'),
                              } as Record<string, string>
                            )[item.code] || tr('暂时无法删除')}
                          </span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                <button
                  className="button danger"
                  disabled={!selectedIds.size || deletingIds.size > 0}
                  onClick={() =>
                    void trashRecordings(
                      records.filter((item) => selectedIds.has(item.recording_id)),
                      true,
                    )
                  }
                >
                  <Trash2 size={16} />
                  {deletingIds.size ? tr('正在删除') : tr('删除所选')}
                </button>
              </div>
            )}
            {lastTrashed.length > 0 && !globalOpen && (
              <div className="record-trash-undo" role="status">
                <span>
                  {lastTrashed.length === 1
                    ? lastTrashed[0].title
                    : tr('{0} 条录音', lastTrashed.length)}
                  {tr('已移到已删除')}
                </span>
                <button
                  className="text-button"
                  disabled={restoringTrash}
                  onClick={() => void restoreTrashed()}
                >
                  <Undo2 size={16} />
                  {restoringTrash ? tr('正在恢复') : tr('恢复')}
                </button>
                <button
                  className="icon"
                  aria-label={tr('关闭删除提示')}
                  onClick={() => setLastTrashed([])}
                >
                  <X size={16} />
                </button>
              </div>
            )}
            {deleteDialogs.dialog}
            {logoutDialogs.dialog}
            <input
              ref={input}
              className="file-input"
              type="file"
              accept="audio/*,.m4a,.wav,.mp3,.aac,.mp4,.ogg,.webm"
              aria-label={tr('选择要转写的音频文件')}
              onChange={(event) => {
                const file = event.target.files?.[0];
                event.target.value = '';
                if (file) beginImport(file, file.name.replace(/\.[^.]+$/, ''));
              }}
            />
            {echoOpen && active(live) && (
              <button
                className="echo-active-recording"
                onClick={() => {
                  echoScroll.current = window.scrollY;
                  setEchoOpen(false);
                  setMinimized(false);
                }}
              >
                <AudioLines size={20} />
                <span>
                  {live?.phase === 'paused' ? tr('返回已暂停的录音') : tr('返回正在进行的录音')}
                </span>
                <time>{clock(live?.seconds || 0)}</time>
              </button>
            )}
            <EchoPage
              key={historyOwner}
              model={echoModel}
              date={echoDate}
              visible={echoOpen}
              navigate={echoNavigate}
              openSettings={() => setSheet('echoOptions')}
              setupText={() => setSheet('echoProvider')}
              onError={handleEchoError}
              onRecording={async (id, version) => {
                const scroll = window.scrollY,
                  libraryPosition = libraryScroll.current;
                const source: KnowledgeSource = {
                  recording_id: id,
                  source_id: id,
                  minutes_version: version || 0,
                };
                await openSourceRecording(source);
                libraryScroll.current = libraryPosition;
                echoScroll.current = scroll;
                echoReturn.current = true;
                setEchoOpen(false);
              }}
            />
          </main>
        </div>
      </ChatContext.Provider>
    </RecordingContextProvider>
  );
}
function dayLabel(timestamp: number) {
  return dateBucket(timestamp);
}
function dateTime(timestamp: number) {
  return new Date(timestamp * 1000).toLocaleString(uiLocale, {
    timeZone: libraryZone,
    month: 'long',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  });
}
function durationOf(snapshot?: Snapshot | null) {
  return Math.max(0, ...(snapshot?.utterances || []).map((u) => (u.end_ms || 0) / 1000));
}
function phaseLabel(phase: string, recordOnly = false) {
  if (recordOnly) {
    if (phase === 'recording') return tr('正在收音');
    if (phase === 'finishing') return tr('原音保存中');
    if (phase === 'completed') return tr('录音已保存');
  }
  return (
    (
      {
        preparing: tr('准备录音'),
        recording: tr('正在转写'),
        paused: tr('已暂停'),
        finishing: tr('正在生成最终文字'),
        completed: tr('转写完成'),
        error: tr('录音已停止'),
      } as Record<string, string>
    )[phase] || phase
  );
}
function downloadBlob(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function downloadText(title: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `${title}.txt`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
export default App;

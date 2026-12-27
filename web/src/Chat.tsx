import { t as tr, locale as uiLocale } from './i18n';
import { installation } from './installation';
import MobileSheet from './MobileSheet';
import ChatActivity from './ChatActivity';
import type { ActivityStep } from './ChatActivity';
import BrandMark from './BrandMark';
import CopyTextButton from './CopyTextButton';
import { useChatViewport } from './useChatViewport';
import { useRecordingContext } from './RecordingContext';
import { chatFailure, safeTraceValue } from './chatFailure';
import SwipeRow from './SwipeRow';
import MeetingWelcome from './MeetingWelcome';
import type { MeetingInfo } from './MeetingWelcome';
import { shortChatTitle } from './chatTitle';
import ChatComposer from './ChatComposer';
import { ChatContext } from './ChatContext';
import Markdown from './Markdown';
import { useEffect, useRef, useState, useContext } from 'react';
import {
  ArrowUp,
  MessageCircle,
  LoaderCircle,
  RefreshCw,
  X,
  Plus,
  Pencil,
  ChevronRight,
  History,
} from 'lucide-react';
import { request, consumeSSE, ApiError, hasUsableMinutes } from './api';
import type { Message } from './api';
import { useNativeDialog } from './NativeDialog';
import ScopeSelector, { scopeLabel, scopeKey } from './ScopeSelector';
import type { KnowledgeScope } from './ScopeSelector';
import type { FolderData } from './Folders';
import { Sources, SourcePreview, CoverageLine } from './KnowledgeSources';
import type { KnowledgeSource, Coverage } from './KnowledgeSources';
import { errorMessage } from './session';
type ChatMessage = Message & {
  activity?: ActivityStep[];
  scope_revision?: number;
  scope_snapshot?: KnowledgeScope;
  finished_at?: number;
  server_id?: string;
  sources?: KnowledgeSource[];
  coverage?: Coverage;
  retrieving?: boolean;
  materials_changed?: boolean;
  response_origin?: string;
};
type Conversation = {
  title_source?: string;
  context_revision?: number;
  scope_revision?: number;
  scope_type?: string;
  scope_filter?: KnowledgeScope;
  scope?: KnowledgeScope;
  id: string;
  title: string;
  recording_id: string | null;
  minutes_version: number | null;
  created_at: number;
  updated_at: number;
  stale: boolean;
};
function chatLabel(item?: Conversation | null) {
  return !item || item.title_source === 'default' ? tr('新对话') : item.title;
}
function chatTime(value: number) {
  if (!value) return '';
  const date = new Date(value * 1000),
    today = new Date();
  const day = (d: Date) =>
    new Intl.DateTimeFormat('en-CA', {
      timeZone: 'Asia/Shanghai',
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(d);
  const time = new Intl.DateTimeFormat(uiLocale, {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);
  return day(date) === day(today)
    ? tr('今天 {0}', time)
    : day(date) === day(new Date(Date.now() - 86400000))
      ? tr('昨天 {0}', time)
      : `${day(date)} ${time}`;
}
export default function Chat({
  imageContext,
  recordingId,
  close,
  onError,
  meetingInfo,
  pageLayout = false,
  embedded = false,
  globalScope,
  folders,
  suspended = false,
  onOpenRecording,
  minutesReady,
  minutesState,
  onViewTranscript,
  onViewReport,
}: {
  imageContext?: { recording_id: string; occurrence_id: string; label: string };
  meetingInfo?: MeetingInfo;
  pageLayout?: boolean;
  minutesReady?: boolean;
  minutesState?: string;
  onViewTranscript?: () => void;
  onViewReport?: () => void;
  suspended?: boolean;
  onOpenRecording?: (source: KnowledgeSource) => Promise<void>;
  globalScope?: KnowledgeScope;
  folders?: FolderData | null;
  embedded?: boolean;
  recordingId?: string;
  close: () => void;
  onError: (e: unknown) => void;
}) {
  const [selectedImage, setSelectedImage] = useState(imageContext);
  useEffect(() => {
    setSelectedImage(imageContext);
  }, [imageContext]);
  const environment = useContext(ChatContext),
    isGlobal = !!globalScope;
  const lastKey =
    'glean:chat:last:' + environment.ownerId + ':' + (isGlobal ? 'global' : recordingId || 'none');
  const dialogs = useNativeDialog();
  const [fetchedReady, setFetchedReady] = useState(false);
  const [serverGate, setServerGate] = useState<{
    ready: boolean;
    reason?: string;
  } | null>(null);
  const canSend = isGlobal || (!!(minutesReady ?? fetchedReady) && serverGate?.ready !== false);
  const gateText =
    serverGate?.reason === 'minutes_quality_issue'
      ? tr('这份纪要需要更新后再进行问答')
      : minutesState === 'interrupted'
        ? tr('转写中断，暂时没有可用纪要')
        : minutesState === 'recording'
          ? tr('纪要尚未就绪')
          : minutesState === 'failed'
            ? tr('纪要生成未完成')
            : minutesState === 'ready'
              ? tr('纪要暂无可用内容')
              : tr('纪要正在整理');
  const [expandedSourceIds, setExpandedSourceIds] = useState<Set<string>>(new Set());
  const scopeNoticeTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const [scopeNotice, setScopeNotice] = useState(''),
    [scopeSaving, setScopeSaving] = useState(false);
  const [scope, setScope] = useState<KnowledgeScope>(globalScope || { type: 'global' }),
    [scopeOpen, setScopeOpen] = useState(false),
    [sourcePreview, setSourcePreview] = useState<{
      source: KnowledgeSource;
      messageId: string;
    } | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]),
    [selected, setSelected] = useState<Conversation | null>(null),
    [listOpen, setListOpen] = useState(false);
  const [listLoading, setListLoading] = useState(false),
    [listError, setListError] = useState(''),
    listRequest = useRef(0),
    historyPane = useRef<HTMLElement>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]),
    [cursor, setCursor] = useState<string | null>(null),
    [text, setText] = useState(''),
    [loading, setLoading] = useState(false),
    [streaming, setStreaming] = useState(false),
    [error, setError] = useState(''),
    [retry, setRetry] = useState(''),
    [creating, setCreating] = useState(false);
  const [errorTrace, setErrorTrace] = useState<{
    stage: string;
    status?: number;
    code?: string;
    requestId?: string;
    clientId: string;
  } | null>(null);
  const [voiceEpoch, setVoiceEpoch] = useState(0),
    [clearing, setClearing] = useState(false);
  const voiceBusy = useRef(false),
    retryId = useRef<string | undefined>(undefined);
  const titlePolls = useRef<ReturnType<typeof setTimeout>[]>([]);
  const controller = useRef<AbortController | null>(null),
    generation = useRef(0),
    end = useRef<HTMLDivElement>(null),
    follow = useRef(true),
    mounted = useRef(true);
  const recordingContext = useRecordingContext();
  const path = isGlobal
    ? '/api/chat/conversations'
    : `/api/asr/recordings/${encodeURIComponent(recordingId || '')}/conversations`;
  const draftKey = selected ? 'conversation:' + selected.id : 'draft:' + lastKey;
  const draftState = useRef({ key: draftKey, text });
  draftState.current = { key: draftKey, text };
  function saveDraft() {
    environment.drafts.set(draftState.current.key, draftState.current.text);
  }
  function remember(id: string | null) {
    if (!isGlobal) return;
    try {
      if (id) sessionStorage.setItem(lastKey, id);
      else sessionStorage.removeItem(lastKey);
    } catch {}
  }
  const report = (e: unknown) => {
    setErrorTrace(null);
    setError(errorMessage(e));
    if (e instanceof ApiError && e.status === 401) onError(e);
  };
  useEffect(() => {
    if (isGlobal || minutesReady !== undefined || !recordingId) return;
    let active = true,
      timer: ReturnType<typeof setTimeout>;
    const check = async () => {
      try {
        const [value, record] = await Promise.all([
          request<import('./api').Summary>(
            '/api/asr/recordings/' + encodeURIComponent(recordingId) + '/summary',
          ),
          request<import('./api').Recording>(
            '/api/asr/recordings/' + encodeURIComponent(recordingId),
          ),
        ]);
        if (!active) return;
        const usable =
          record.status === 'completed' &&
          (hasUsableMinutes(value) || !!record.latest_result?.rich_document);
        setFetchedReady(usable);
        if (!usable) timer = setTimeout(check, 3000);
      } catch (e) {
        if (active) {
          report(e);
          timer = setTimeout(check, 5000);
        }
      }
    };
    void check();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [recordingId, isGlobal, minutesReady]);
  async function list() {
    if (!recordingId && !isGlobal) return [];
    const requestId = ++listRequest.current;
    if (isGlobal) {
      setListLoading(true);
      setListError('');
    }
    try {
      let items: Conversation[];
      if (isGlobal) {
        items = (await request<{ items: Conversation[] }>(path)).items;
      } else {
        const value = await request<{
          conversation: Conversation | null;
          chat_ready: boolean;
          chat_unavailable_reason?: string;
        }>(`/api/asr/recordings/${encodeURIComponent(recordingId || '')}/chat`);
        if (mounted.current)
          setServerGate({
            ready: value.chat_ready === true,
            reason: value.chat_unavailable_reason,
          });
        items = value.conversation ? [value.conversation] : [];
      }
      if (mounted.current && requestId === listRequest.current) {
        setConversations(items);
        setSelected((previous) =>
          previous ? items.find((item) => item.id === previous.id) || previous : previous,
        );
      }
      return items;
    } catch (e) {
      if (mounted.current && requestId === listRequest.current && isGlobal)
        setListError(errorMessage(e));
      throw e;
    } finally {
      if (mounted.current && requestId === listRequest.current && isGlobal) setListLoading(false);
    }
  }
  useEffect(() => {
    mounted.current = true;
    setError('');
    const current = generation.current;
    let remembered: string | null = null;
    try {
      remembered = sessionStorage.getItem(lastKey);
    } catch {}
    if (remembered) setLoading(true);
    else setText(environment.drafts.get('draft:' + lastKey) || '');
    void list()
      .then((items) => {
        if (!mounted.current || current !== generation.current) return;
        const restored = isGlobal ? items.find((item) => item.id === remembered) : items[0];
        if (restored) select(restored);
        else {
          remember(null);
          setLoading(false);
        }
      })
      .catch((e) => {
        if (mounted.current) {
          setLoading(false);
          report(e);
        }
      });
    return () => {
      saveDraft();
      mounted.current = false;
      titlePolls.current.forEach(clearTimeout);
      generation.current++;
      controller.current?.abort();
    };
  }, [recordingId, lastKey]);
  useEffect(() => {
    if (suspended) return;
    void list()
      .then((items) => {
        if (mounted.current && selected && !items.some((item) => item.id === selected.id)) create();
      })
      .catch(() => {});
  }, [suspended, minutesReady, minutesState, isGlobal ? 0 : recordingContext.version]);
  const viewport = useRef<HTMLDivElement>(null);
  useChatViewport(viewport, !embedded && !suspended);
  useEffect(() => {
    if (!listOpen && !scopeOpen && !sourcePreview) return;
    const previous = document.activeElement as HTMLElement | null;
    const controls = () => {
      const dialog = Array.from(document.querySelectorAll<HTMLElement>('[role=dialog]'))
        .filter((el) => el.getClientRects().length)
        .at(-1);
      return Array.from(
        dialog?.querySelectorAll<HTMLElement>(
          'button:not(:disabled),input:not(:disabled),textarea:not(:disabled),select:not(:disabled),a[href]',
        ) || [],
      ).filter((el) => el.getClientRects().length);
    };
    controls()[0]?.focus({ preventScroll: true });
    const key = (event: KeyboardEvent) => {
      if (document.querySelector('[role=alertdialog]')) return;
      if (event.key === 'Escape' && !sourcePreview) {
        event.preventDefault();
        event.stopImmediatePropagation();
        if (scopeOpen) setScopeOpen(false);
        else setListOpen(false);
      }
      if (event.key === 'Tab') {
        const items = controls(),
          first = items[0],
          last = items.at(-1);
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
      document.removeEventListener('keydown', key);
      previous?.focus({ preventScroll: true });
    };
  }, [pageLayout, listOpen, scopeOpen, sourcePreview]);
  useEffect(() => {
    if (!listOpen || !pageLayout || suspended) return;
    const root = viewport.current,
      pane = historyPane.current;
    if (!root || !pane) return;
    const trigger = root.querySelector<HTMLElement>('.chat-history-trigger'),
      before = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    const targets = Array.from(
      document.querySelectorAll<HTMLElement>(
        '.sidebar,.global-chat-page .chat-primary-header,.global-chat-page .knowledge-scope-button,.global-chat-page .scope-updated-notice,.global-chat-page .conversation-main',
      ),
    );
    const saved = targets.map((el) => ({
      el,
      inert: el.inert,
      aria: el.getAttribute('aria-hidden'),
    }));
    for (const { el } of saved) {
      el.inert = true;
      el.setAttribute('aria-hidden', 'true');
    }
    const resize = () => {
      root.style.setProperty(
        '--sheet-visible-height',
        (visualViewport?.height || innerHeight) + 'px',
      );
      root.style.setProperty('--sheet-visible-top', (visualViewport?.offsetTop || 0) + 'px');
    };
    resize();
    visualViewport?.addEventListener('resize', resize);
    visualViewport?.addEventListener('scroll', resize);
    const marker = 'glean-chat-history';
    window.history.pushState({ ...window.history.state, [marker]: true }, '');
    const back = () => setListOpen(false);
    window.addEventListener('popstate', back);
    return () => {
      document.body.style.overflow = before;
      for (const { el, inert, aria } of saved) {
        el.inert = inert;
        if (aria === null) el.removeAttribute('aria-hidden');
        else el.setAttribute('aria-hidden', aria);
      }
      visualViewport?.removeEventListener('resize', resize);
      visualViewport?.removeEventListener('scroll', resize);
      window.removeEventListener('popstate', back);
      if (window.history.state?.[marker]) window.history.back();
      trigger?.focus({ preventScroll: true });
    };
  }, [listOpen, pageLayout, suspended]);
  useEffect(() => {
    if (suspended) {
      setListOpen(false);
      setScopeOpen(false);
    }
  }, [suspended]);
  useEffect(() => {
    const change = (event: Event) => {
      const { id, available } = (event as CustomEvent<{ id: string; available: boolean }>).detail;
      if (!id) return;
      if (!available) {
        setMessages((previous) =>
          previous.map((message) => ({
            ...message,
            sources: message.sources?.map((source) =>
              source.recording_id === id
                ? {
                    ...source,
                    available: false,
                    status: 'deleted',
                    excerpt: undefined,
                    text: undefined,
                  }
                : source,
            ),
          })),
        );
        setSourcePreview((previous) =>
          previous?.source.recording_id === id
            ? {
                ...previous,
                source: {
                  ...previous.source,
                  available: false,
                  excerpt: undefined,
                  text: undefined,
                },
              }
            : previous,
        );
      } else {
        setSourcePreview((previous) =>
          previous?.source.recording_id === id
            ? {
                ...previous,
                source: { ...previous.source, available: undefined },
              }
            : previous,
        );
        if (selected) {
          const current = generation.current;
          void request<{ items: ChatMessage[] }>(
            `/api/chat/conversations/${encodeURIComponent(selected.id)}/messages?limit=50`,
          )
            .then((value) => {
              if (current !== generation.current || !mounted.current) return;
              const fresh = new Map(value.items.map((message) => [message.id, message.sources]));
              setMessages((previous) =>
                previous.map((message) =>
                  fresh.has(message.server_id || message.id)
                    ? {
                        ...message,
                        sources: fresh.get(message.server_id || message.id),
                      }
                    : message,
                ),
              );
            })
            .catch(() => {});
        }
      }
    };
    window.addEventListener('glean:recording-availability', change);
    return () => window.removeEventListener('glean:recording-availability', change);
  }, [selected?.id, lastKey]);
  async function history(conversation: Conversation, more = false) {
    const current = generation.current;
    setLoading(true);
    try {
      const data = await request<{
        items: ChatMessage[];
        next_cursor: string | null;
        context_revision?: number;
      }>(
        `/api/chat/conversations/${encodeURIComponent(conversation.id)}/messages?limit=50${more && cursor ? '&before=' + encodeURIComponent(cursor) : ''}`,
      );
      if (current === generation.current && mounted.current) {
        setMessages((previous) =>
          (more ? [...data.items, ...previous] : data.items).sort(
            (a, b) => a.created_at - b.created_at,
          ),
        );
        setCursor(data.next_cursor);
        if (!isGlobal && typeof data.context_revision === 'number') {
          setSelected((previous) =>
            previous?.id === conversation.id
              ? { ...previous, context_revision: data.context_revision }
              : previous,
          );
          if (data.context_revision !== conversation.context_revision) void list().catch(() => {});
        }
      }
    } catch (e) {
      if (current === generation.current && mounted.current) report(e);
    } finally {
      if (current === generation.current && mounted.current) setLoading(false);
    }
  }
  function select(conversation: Conversation) {
    if (selected?.id === conversation.id) {
      setListOpen(false);
      return;
    }
    saveDraft();
    remember(conversation.id);
    clearTimeout(scopeNoticeTimer.current);
    setScopeNotice('');
    if (isGlobal) setScope(conversation.scope || conversation.scope_filter || { type: 'global' });
    controller.current?.abort();
    generation.current++;
    setStreaming(false);
    setMessages([]);
    setCursor(null);
    setText(environment.drafts.get('conversation:' + conversation.id) || '');
    setError('');
    setRetry('');
    setSourcePreview(null);
    setScopeOpen(false);
    setSelected(conversation);
    setListOpen(false);
    follow.current = true;
    void history(conversation);
  }
  function create(nextScope = scope) {
    setLoading(false);
    setVoiceEpoch((value) => value + 1);
    saveDraft();
    remember(null);
    controller.current?.abort();
    generation.current++;
    setStreaming(false);
    setMessages([]);
    setCursor(null);
    setText(environment.drafts.get('draft:' + lastKey) || '');
    setError('');
    setRetry('');
    clearTimeout(scopeNoticeTimer.current);
    setScopeNotice('');
    setSourcePreview(null);
    setScopeOpen(false);
    setSelected(null);
    setListOpen(false);
    if (isGlobal) setScope(nextScope);
    follow.current = true;
  }
  async function rename(conversation: Conversation) {
    const title = await dialogs.prompt({
      title: tr('对话名称'),
      value: chatLabel(conversation),
      maxLength: 100,
      confirmText: tr('保存'),
    });
    if (!title?.trim()) return;
    try {
      await request(`/api/chat/conversations/${encodeURIComponent(conversation.id)}`, {
        method: 'PATCH',
        body: JSON.stringify({ title: title.trim() }),
      });
      await list();
    } catch (e) {
      report(e);
    }
  }
  function showScopeNotice(message: string) {
    clearTimeout(scopeNoticeTimer.current);
    setScopeNotice(message);
    scopeNoticeTimer.current = setTimeout(() => setScopeNotice(''), 2600);
  }
  useEffect(() => () => clearTimeout(scopeNoticeTimer.current), []);
  async function saveScope(value: KnowledgeScope) {
    if (streaming) throw new Error(tr('请先停止生成，再修改资料范围'));
    if (!selected) {
      setScope(value);
      setScopeOpen(false);
      showScopeNotice(tr('资料范围已更新，之后的问题使用新范围'));
      return;
    }
    const current = generation.current,
      id = selected.id;
    setScopeSaving(true);
    try {
      const updated = await request<Conversation>(
        `/api/chat/conversations/${encodeURIComponent(id)}`,
        {
          method: 'PATCH',
          body: JSON.stringify({
            scope: value,
            expected_scope_revision: selected.scope_revision || 1,
          }),
        },
      );
      if (current !== generation.current || !mounted.current) return;
      if (scopeKey(updated.scope || updated.scope_filter || { type: 'global' }) !== scopeKey(value))
        throw new Error(tr('资料范围尚未保存，请稍后重试'));
      const merged = { ...selected, ...updated };
      setSelected(merged);
      setScope(merged.scope || merged.scope_filter || value);
      setConversations((previous) =>
        previous.map((item) => (item.id === id ? { ...item, ...updated } : item)),
      );
      showScopeNotice(tr('资料范围已更新，之后的问题使用新范围'));
      setScopeOpen(false);
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) onError(e);
      if (e instanceof ApiError && e.code === 'scope_revision_conflict') {
        await list();
        throw new Error(tr('资料范围已在其他窗口更新，请关闭后重新选择'));
      }
      throw e;
    } finally {
      if (mounted.current) setScopeSaving(false);
    }
  }
  async function remove(conversation: Conversation) {
    if (
      !(await dialogs.confirm({
        title: tr('删除对话？'),
        body: tr('对话及其历史消息将删除，录音和会议纪要会保留。'),
        confirmText: tr('删除'),
        danger: true,
      }))
    )
      return;
    if (selected?.id === conversation.id) {
      controller.current?.abort();
      generation.current++;
      setSelected(null);
      setLoading(false);
      setStreaming(false);
      setMessages([]);
      setListOpen(true);
    }
    try {
      await request(`/api/chat/conversations/${encodeURIComponent(conversation.id)}`, {
        method: 'DELETE',
      });
      await list();
    } catch (e) {
      report(e);
    }
  }
  async function clearContext() {
    if (clearing || voiceBusy.current) return;
    if (
      !(await dialogs.confirm({
        title: tr('清空本次问答？'),
        body: tr('将停止当前回答并清空这条录音的问答上下文，录音和纪要保留。'),
        confirmText: tr('清空上下文'),
      }))
    )
      return;
    controller.current?.abort();
    generation.current++;
    const current = generation.current;
    setStreaming(false);
    setClearing(true);
    setVoiceEpoch((value) => value + 1);
    setMessages((previous) =>
      previous.map((item) =>
        item.status === 'generating' ? { ...item, status: 'cancelled' } : item,
      ),
    );
    try {
      const value = await request<{ conversation: Conversation | null }>(
        `/api/asr/recordings/${encodeURIComponent(recordingId || '')}/chat/clear`,
        { method: 'POST' },
      );
      if (!mounted.current || current !== generation.current) return;
      setSelected(value.conversation);
      setConversations(value.conversation ? [value.conversation] : []);
      setMessages([]);
      setCursor(null);
      setSourcePreview(null);
      setError('');
      setRetry('');
      retryId.current = undefined;
      follow.current = true;
    } catch (e) {
      if (current === generation.current) report(e);
    } finally {
      if (mounted.current && current === generation.current) setClearing(false);
    }
  }
  function retryFailure() {
    if (
      ['context_changed_retry', 'scope_changed_retry', 'chat_in_progress'].includes(
        errorTrace?.code || '',
      )
    ) {
      void list()
        .then((items) => {
          const actual = isGlobal ? items.find((item) => item.id === selected?.id) : items[0];
          if (actual) {
            setSelected(actual);
            return history(actual);
          }
        })
        .then(() => {
          setError('');
          setErrorTrace(null);
          setRetry('');
        })
        .catch(report);
      return;
    }
    void send(retry);
  }
  useEffect(() => {
    if (follow.current) {
      const pane = end.current?.closest('.chat-messages');
      pane?.scrollTo({
        top: pane.scrollHeight,
        behavior: streaming ? 'instant' : 'smooth',
      });
    }
  }, [messages, streaming]);
  useEffect(() => {
    const pane = end.current?.closest('.chat-messages');
    if (!pane || suspended) return;
    const followComposer = () => {
      if (follow.current && pane.querySelector('.message'))
        pane.scrollTo({ top: pane.scrollHeight, behavior: 'instant' });
    };
    pane.addEventListener('glean:composer-layout', followComposer);
    return () => pane.removeEventListener('glean:composer-layout', followComposer);
  }, [suspended]);
  async function send(question = text, messageId?: string) {
    if (
      !question.trim() ||
      streaming ||
      creating ||
      loading ||
      !canSend ||
      voiceBusy.current ||
      clearing ||
      (!isGlobal && serverGate?.ready !== true)
    )
      return;
    let conversation = selected;
    if (!conversation && isGlobal) {
      setCreating(true);
      const current = generation.current;
      try {
        conversation = await request<Conversation>(path, {
          method: 'POST',
          body: JSON.stringify(isGlobal ? { scope } : {}),
        });
        if (!mounted.current || current !== generation.current) return;
        setSelected(conversation);
        setScope(conversation.scope || conversation.scope_filter || { type: 'global' });
        remember(conversation.id);
        setConversations((previous) => [
          conversation!,
          ...previous.filter((item) => item.id !== conversation!.id),
        ]);
        environment.drafts.set('draft:' + lastKey, '');
      } catch (e) {
        report(e);
        return;
      } finally {
        if (mounted.current) setCreating(false);
      }
    }
    if (!conversation)
      conversation = {
        id: '',
        title: meetingInfo?.title || tr('会议问答'),
        recording_id: recordingId || '',
        minutes_version: null,
        created_at: 0,
        updated_at: 0,
        stale: false,
        context_revision: 0,
      };
    environment.drafts.set(conversation.id ? 'conversation:' + conversation.id : draftKey, '');
    const current = generation.current,
      abort = (controller.current = new AbortController());
    setText('');
    setError('');
    setErrorTrace(null);
    setRetry('');
    setStreaming(true);
    follow.current = true;
    const id =
        messageId || (question === retry ? retryId.current : undefined) || crypto.randomUUID(),
      answerId = `${id}-answer`,
      now = Date.now() / 1000;
    retryId.current = id;
    setMessages((previous) => [
      ...previous.filter((item) => item.id !== id && item.id !== answerId),
      { id, role: 'user', content: question, status: 'ready', created_at: now },
      {
        id: answerId,
        role: 'assistant',
        content: '',
        status: 'generating',
        created_at: now,
      },
    ]);
    let buffered: Partial<ChatMessage> = {},
      timer: ReturnType<typeof setTimeout> | undefined,
      activities: ActivityStep[] = [];
    const flush = () => {
      clearTimeout(timer);
      timer = undefined;
      const patch = buffered;
      buffered = {};
      if (generation.current === current && mounted.current && Object.keys(patch).length)
        setMessages((previous) =>
          previous.map((message) => (message.id === answerId ? { ...message, ...patch } : message)),
        );
    };
    const update = (value: Partial<ChatMessage>) => {
      buffered = { ...buffered, ...value };
      if (!timer) timer = setTimeout(flush, 40);
    };
    let answer = '',
      completed = false,
      stage = tr('提交请求'),
      responseStatus: number | undefined,
      requestId: string | undefined;
    try {
      const response = await fetch(
        isGlobal
          ? `/api/chat/conversations/${encodeURIComponent(conversation.id)}/messages`
          : `/api/asr/recordings/${encodeURIComponent(recordingId || '')}/chat/messages`,
        {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            message: question,
            client_message_id: id,
            ...(selectedImage
              ? {
                  image_context: {
                    recording_id: selectedImage.recording_id,
                    occurrence_id: selectedImage.occurrence_id,
                  },
                }
              : {}),
            ...(!isGlobal
              ? {
                  expected_context_revision: conversation.context_revision || 0,
                }
              : {}),
          }),
          signal: abort.signal,
        },
      );
      responseStatus = response.status;
      requestId = safeTraceValue(
        response.headers.get('x-request-id') || response.headers.get('x-trace-id'),
      );
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        if (response.status === 409 && body.error?.code === 'message_already_exists') {
          const actual = conversation.id ? conversation : (await list())[0];
          if (actual) {
            setSelected(actual);
            await history(actual);
          }
          completed = true;
          return;
        }
        throw chatFailure(response.status, body);
      }
      if (!response.body) throw new Error(tr('浏览器未返回流式响应'));
      stage = tr('生成回答');
      await consumeSSE(response.body.getReader(), (event, data) => {
        if (current !== generation.current || !mounted.current) return;
        if (event === 'meta' && typeof data.message_id === 'string') {
          requestId = safeTraceValue(data.request_id) || requestId;
          if (!isGlobal && typeof data.conversation_id === 'string') {
            conversation = {
              ...conversation!,
              id: data.conversation_id,
              context_revision:
                typeof data.context_revision === 'number' ? data.context_revision : 0,
            };
            setSelected(conversation);
          }
          update({
            server_id: data.message_id,
            ...(typeof data.scope_revision === 'number'
              ? { scope_revision: data.scope_revision }
              : {}),
            ...(data.scope_snapshot
              ? { scope_snapshot: data.scope_snapshot as KnowledgeScope }
              : {}),
            ...(typeof data.created_at === 'number' ? { created_at: data.created_at } : {}),
          });
        } else if (event === 'activity' && data.step && typeof data.step === 'object') {
          const step = data.step as ActivityStep;
          if (typeof step.id === 'string' && typeof step.label === 'string') {
            const at = activities.findIndex((x) => x.id === step.id);
            activities =
              at < 0
                ? [...activities, step].slice(0, 16)
                : activities.map((x, i) => (i === at ? step : x));
            update({ activity: activities });
          }
        } else if (event === 'retrieval')
          update({
            retrieving: true,
            coverage: data.coverage as Coverage,
            materials_changed: data.materials_changed === true,
          });
        else if (event === 'sources') {
          const sources = Array.isArray(data.sources)
            ? data.sources
            : Array.isArray(data.items)
              ? data.items
              : [];
          update({ sources: sources as KnowledgeSource[], retrieving: false });
        } else if (event === 'delta' && typeof data.text === 'string') {
          answer += data.text;
          update({ content: answer });
        } else if (event === 'done') {
          completed = true;
          if (['pending', 'queued', 'generating'].includes(String(data.title_status)))
            for (const delay of [1500, 4000, 8000])
              titlePolls.current.push(
                setTimeout(() => {
                  if (mounted.current) void list().catch(() => {});
                }, delay),
              );
          update({
            ...(typeof data.finished_at === 'number' ? { finished_at: data.finished_at } : {}),
            status: 'ready',
            retrieving: false,
            response_origin:
              typeof data.response_origin === 'string' ? data.response_origin : undefined,
            ...(!answer && data.response_origin === 'coverage_notice'
              ? { content: tr('当前范围暂未找到可用依据，请调整范围后重试。') }
              : {}),
            ...(data.coverage ? { coverage: data.coverage as Coverage } : {}),
          });
        } else if (event === 'error')
          throw chatFailure(response.status, {
            error: { code: data.code, message: data.message },
          });
      });
      if (!completed) throw new Error(tr('回答连接中断，已收到的内容保留，可重试'));
      if (generation.current === current && mounted.current) void list().catch(() => {});
    } catch (e) {
      if (generation.current !== current || !mounted.current) return;
      const userCancelled = abort.signal.aborted;
      if (!userCancelled) abort.abort();
      if (userCancelled) update({ status: 'cancelled', retrieving: false, content: answer });
      else {
        update({ status: 'failed', retrieving: false, content: answer });
        setErrorTrace({
          stage,
          status: responseStatus,
          code:
            e instanceof ApiError
              ? e.code
              : stage === tr('生成回答')
                ? 'stream_incomplete'
                : 'network_error',
          requestId,
          clientId: id,
        });
        setError(errorMessage(e));
        setText((previous) => {
          if (previous) return previous;
          environment.drafts.set(draftState.current.key, question);
          return question;
        });
        setRetry(question);
        if (e instanceof ApiError && e.status === 401) onError(e);
      }
    } finally {
      flush();
      if (generation.current === current && mounted.current) {
        setStreaming(false);
        controller.current = null;
      }
    }
  }
  return (
    <div
      ref={viewport}
      style={suspended ? { display: 'none' } : undefined}
      className={pageLayout ? 'global-chat-page' : embedded ? 'embedded-chat' : 'chat-backdrop'}
    >
      <section
        className={'chat-panel multi-chat conversation-first ' + (listOpen ? 'history-open' : '')}
        role={pageLayout || embedded ? 'region' : 'dialog'}
        aria-modal={pageLayout || embedded ? undefined : true}
        aria-label={tr('纪要对话')}
      >
        {isGlobal ? (
          <>
            <header className="chat-primary-header">
              <div className="chat-current-title">
                <span className="chat-heading-copy">
                  <span className="chat-heading-label">
                    {installation.ai ? tr('问问 Glean') : tr('搜索原文')}
                  </span>
                  <span className="chat-title-line">
                    <strong aria-label={chatLabel(selected)} title={chatLabel(selected)}>
                      {shortChatTitle(chatLabel(selected))}
                    </strong>
                    {selected && canSend && (
                      <button
                        className="icon chat-title-edit"
                        aria-label={tr('编辑对话标题')}
                        onClick={() => void rename(selected)}
                      >
                        <Pencil size={15} />
                      </button>
                    )}
                  </span>
                </span>
              </div>
              <div className="chat-header-actions">
                <button
                  className="icon chat-history-trigger"
                  aria-label={tr('查看对话历史')}
                  aria-expanded={listOpen}
                  onClick={() => {
                    setListOpen(true);
                    void list().catch((e) => {
                      if (e instanceof ApiError && e.status === 401) onError(e);
                    });
                  }}
                >
                  <History size={18} />
                  <span>{tr('历史')}</span>
                </button>
                {canSend ? (
                  <button
                    className="icon chat-new-always"
                    aria-label={tr('新建对话')}
                    disabled={creating}
                    onClick={() => create()}
                  >
                    <Plus size={18} />
                    <span>{tr('新对话')}</span>
                  </button>
                ) : (
                  <span className="chat-disabled-action-slot" aria-hidden="true" />
                )}
                {!embedded && (
                  <button className="icon" aria-label={tr('关闭对话')} onClick={close}>
                    <X size={20} />
                  </button>
                )}
              </div>
            </header>
          </>
        ) : (
          <div className="meeting-chat-tools">
            <button
              className="text-button meeting-clear-context"
              aria-busy={clearing}
              disabled={clearing || loading}
              onClick={() => void clearContext()}
            >
              <RefreshCw size={15} className={clearing ? 'spin' : undefined} />
              <span>{clearing ? tr('正在清空') : tr('清空上下文')}</span>
            </button>
            {!embedded && (
              <button className="icon" aria-label={tr('关闭对话')} onClick={close}>
                <X size={20} />
              </button>
            )}
          </div>
        )}
        {isGlobal && (
          <button
            className="knowledge-scope-button"
            disabled={streaming || creating || scopeSaving}
            title={streaming ? tr('请先停止生成，再修改资料范围') : tr('修改资料范围')}
            onClick={() => setScopeOpen(true)}
          >
            <span>{tr('资料范围')}</span>
            <strong>
              {scopeLabel(selected?.scope || selected?.scope_filter || scope, folders)}
            </strong>
            <ChevronRight size={15} />
          </button>
        )}
        {scopeNotice && (
          <div className="detail-copy-toast scope-success-toast" role="status">
            {scopeNotice}
          </div>
        )}
        {isGlobal && listOpen && (
          <button
            className="chat-history-scrim"
            aria-label={tr('关闭对话历史')}
            onClick={() => setListOpen(false)}
          />
        )}
        <div className="chat-layout">
          {isGlobal && (
            <MobileSheet dismiss={() => setListOpen(false)} active={listOpen && pageLayout}>
              <aside
                ref={historyPane}
                className="conversation-list"
                role={listOpen ? 'dialog' : undefined}
                aria-modal={listOpen ? true : undefined}
                aria-label={tr('对话历史')}
              >
                <div className="sheet-grab history-grab" aria-hidden="true">
                  <i />
                </div>
                <header>
                  <span>{tr('历史')}</span>
                  <button
                    className="icon history-close"
                    aria-label={tr('关闭历史列表')}
                    onClick={() => setListOpen(false)}
                  >
                    <X size={18} />
                  </button>
                </header>
                <div className="conversation-history-scroll ios-scroll" aria-busy={listLoading}>
                  {listLoading ? (
                    <p className="conversation-tip history-status" role="status">
                      <LoaderCircle size={18} className="spin" />
                      {tr('正在读取历史…')}
                    </p>
                  ) : listError ? (
                    <div className="conversation-tip history-status" role="alert">
                      <p>{tr('历史暂未读取')}</p>
                      <button
                        className="text-button"
                        onClick={() =>
                          void list().catch((e) => {
                            if (e instanceof ApiError && e.status === 401) onError(e);
                          })
                        }
                      >
                        {tr('重试')}
                      </button>
                    </div>
                  ) : !conversations.length ? (
                    <p className="conversation-tip">{tr('还没有对话，发送第一条问题后会保存。')}</p>
                  ) : (
                    conversations.map((conversation) => (
                      <SwipeRow
                        className="conversation-swipe"
                        key={conversation.id}
                        id={'conversation:' + conversation.id}
                        label={chatLabel(conversation)}
                        remove={() => void remove(conversation)}
                        disabled={clearing}
                      >
                        <div
                          className={
                            'conversation-row ' +
                            (selected?.id === conversation.id ? 'selected' : '')
                          }
                          key={conversation.id}
                        >
                          <button
                            className="conversation-select"
                            onClick={() => select(conversation)}
                          >
                            <MessageCircle size={15} />
                            <span>
                              <strong
                                aria-label={chatLabel(conversation)}
                                title={chatLabel(conversation)}
                              >
                                {shortChatTitle(chatLabel(conversation))}
                              </strong>
                              <time>
                                {chatTime(conversation.updated_at || conversation.created_at)}
                              </time>
                            </span>
                          </button>
                        </div>
                      </SwipeRow>
                    ))
                  )}
                </div>
              </aside>
            </MobileSheet>
          )}
          <div className="conversation-main">
            {selected?.stale && (
              <div className="stale-note">
                {isGlobal
                  ? tr('纪要已有新版本，历史回答保留当时引用。')
                  : tr('当前问答基于旧版纪要或背景标注，清空上下文后使用最新版。')}
              </div>
            )}
            <div
              className="chat-messages ios-scroll"
              onWheel={() => {
                follow.current = false;
              }}
              onTouchMove={() => {
                follow.current = false;
              }}
              onScroll={(event) => {
                const element = event.currentTarget;
                follow.current =
                  element.scrollHeight - element.scrollTop - element.clientHeight < 70;
              }}
            >
              {cursor && selected && (
                <button
                  className="history-more"
                  disabled={loading}
                  onClick={() => void history(selected, true)}
                >
                  {tr('加载更早消息')}
                </button>
              )}
              {loading ? (
                <div className="chat-loading">
                  <LoaderCircle size={18} className="spin" />
                </div>
              ) : null}
              {!isGlobal && !messages.length && !loading && (
                <MeetingWelcome
                  info={meetingInfo}
                  ready={canSend}
                  disabled={loading || clearing || streaming || serverGate?.ready !== true}
                  send={(question) => void send(question)}
                />
              )}{' '}
              {isGlobal && !messages.length && !loading && canSend && (
                <div className="chat-empty">
                  <span>
                    <BrandMark size={54} />
                  </span>
                  <h3>{installation.ai ? tr('从纪要里找答案') : tr('搜索原文')}</h3>
                  <p>
                    {installation.ai
                      ? tr('仅基于所选范围回答，提供来源与覆盖说明。')
                      : tr('输入原文中的词语，查找所选资料里的匹配段落。')}
                  </p>
                  {installation.ai && (
                    <button
                      className="suggestion"
                      onClick={() => void send(tr('有哪些关键结论和待办？'))}
                    >
                      {tr('有哪些关键结论和待办？')}
                      <ArrowUp size={14} />
                    </button>
                  )}
                </div>
              )}
              {messages.map((message) => (
                <article className={`message ${message.role}`} key={message.id}>
                  <div className="message-heading">
                    <span className="message-role">
                      {message.role === 'user' ? (
                        tr('你')
                      ) : (
                        <>
                          <BrandMark size={16} />
                          Glean
                        </>
                      )}
                    </span>
                    {isGlobal &&
                      message.role === 'assistant' &&
                      typeof message.scope_revision === 'number' &&
                      message.scope_revision < (selected?.scope_revision || 1) && (
                        <small className="historical-scope">
                          {tr('此前资料范围 ·')} {scopeLabel(message.scope_snapshot, folders)}
                        </small>
                      )}
                    <time className="message-time">{chatTime(message.created_at)}</time>
                    {message.role === 'assistant' && message.content && (
                      <CopyTextButton
                        text={message.content}
                        iconOnly
                        iconSize={14}
                        className="message-copy-button"
                        label={tr('复制 Glean 消息')}
                      />
                    )}
                  </div>
                  <ChatActivity
                    steps={message.activity || []}
                    live={message.status === 'generating'}
                    answerStarted={!!message.content}
                    incomplete={['cancelled', 'failed', 'interrupted'].includes(message.status)}
                  />
                  <div className="message-content">
                    {message.retrieving && !message.content ? (
                      <span className="retrieval-state">
                        <LoaderCircle size={13} className="spin" />
                        {tr('查找纪要与文本稿…')}
                      </span>
                    ) : (
                      (message.content ? (
                        message.role === 'assistant' ? (
                          <Markdown text={message.content} />
                        ) : (
                          message.content
                        )
                      ) : null) ||
                      (message.status === 'generating' ? (
                        <span className="thinking">
                          <i />
                          <i />
                          <i />
                        </span>
                      ) : message.status === 'cancelled' ? (
                        tr('已停止生成')
                      ) : (
                        tr('未收到回答')
                      ))
                    )}
                    {message.status === 'generating' && message.content && <i className="cursor" />}
                  </div>
                  {message.sources?.length ? (
                    <Sources
                      sources={message.sources}
                      expanded={expandedSourceIds.has(message.server_id || message.id)}
                      onExpandedChange={(value) =>
                        setExpandedSourceIds((previous) => {
                          const next = new Set(previous),
                            key = message.server_id || message.id;
                          if (value) next.add(key);
                          else next.delete(key);
                          return next;
                        })
                      }
                      open={(source) =>
                        setSourcePreview({
                          source,
                          messageId: message.server_id || message.id,
                        })
                      }
                    />
                  ) : null}
                  {message.coverage && <CoverageLine coverage={message.coverage} />}{' '}
                  {message.materials_changed && (
                    <p className="coverage-line">{tr('资料已更新，本轮使用最新可用资料。')}</p>
                  )}
                  {['cancelled', 'failed', 'interrupted'].includes(message.status) && (
                    <small className="message-state">
                      {message.status === 'cancelled'
                        ? tr('已停止')
                        : message.status === 'interrupted'
                          ? tr('连接中断')
                          : tr('回答未完成')}
                    </small>
                  )}
                </article>
              ))}
              <div ref={end} />
            </div>
            {error && (
              <div className="chat-error" role="alert">
                <div>
                  <span>{error}</span>
                  {errorTrace && (
                    <small className="chat-error-trace">
                      {errorTrace.stage}
                      {errorTrace.status ? ` · HTTP ${errorTrace.status}` : ''}
                      {errorTrace.code ? ` · ${errorTrace.code}` : ''} {tr('· 请求')}{' '}
                      {errorTrace.requestId || errorTrace.clientId.slice(0, 8)}
                    </small>
                  )}
                </div>
                {retry && (
                  <button disabled={streaming} onClick={retryFailure}>
                    <RefreshCw size={13} />
                    {['context_changed_retry', 'scope_changed_retry', 'chat_in_progress'].includes(
                      errorTrace?.code || '',
                    )
                      ? tr('刷新对话')
                      : tr('重试')}
                  </button>
                )}
              </div>
            )}
            {selectedImage && (
              <div className="image-chat-context">
                <span>
                  {tr('正在问：')}
                  {selectedImage.label}
                </span>
                <button aria-label={tr('取消图片范围')} onClick={() => setSelectedImage(undefined)}>
                  <X size={15} />
                </button>
              </div>
            )}
            {canSend && (
              <ChatComposer
                onBusy={(value) => {
                  voiceBusy.current = value;
                }}
                text={text}
                onText={(value) => {
                  setText(value);
                  environment.drafts.set(draftKey, value);
                }}
                send={send}
                stop={() => controller.current?.abort()}
                streaming={streaming}
                disabled={
                  loading || creating || clearing || (!isGlobal && serverGate?.ready !== true)
                }
                microphoneBusy={environment.microphoneBusy}
                scopeKey={
                  voiceEpoch +
                  ':' +
                  lastKey +
                  ':' +
                  (selected?.id || 'draft') +
                  ':' +
                  (selected?.scope_revision || 1)
                }
                suspended={suspended}
                global={isGlobal}
                onError={(e) => {
                  if (e instanceof ApiError && e.status === 401) onError(e);
                }}
              />
            )}
            {!canSend && (
              <div className="chat-readonly-gate" role="status">
                <p>{gateText}</p>
                <small>
                  {messages.length
                    ? tr('历史对话仅供查看，不能继续提问')
                    : tr('纪要就绪后即可对话，原音与文字已保留')}
                </small>
                <div>
                  {onViewTranscript && serverGate?.reason !== 'minutes_quality_issue' && (
                    <button className="text-button" onClick={onViewTranscript}>
                      {tr('查看文字与回听')}
                    </button>
                  )}
                  {onViewReport &&
                    (minutesState === 'failed' ||
                      serverGate?.reason === 'minutes_quality_issue') && (
                      <button className="text-button" onClick={onViewReport}>
                        {tr('查看报告')}
                      </button>
                    )}
                </div>
              </div>
            )}
          </div>
        </div>
        {scopeOpen && (
          <ScopeSelector
            initialFolders={folders}
            initial={selected?.scope || selected?.scope_filter || scope}
            close={() => setScopeOpen(false)}
            choose={saveScope}
          />
        )}
        {sourcePreview && (
          <SourcePreview
            onOpenRecording={onOpenRecording || environment.onOpenRecording}
            source={sourcePreview.source}
            messageId={sourcePreview.messageId}
            conversationId={selected!.id}
            close={() => setSourcePreview(null)}
          />
        )}
        {dialogs.dialog}
      </section>
    </div>
  );
}

import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { useEffect, useState, useLayoutEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { request } from './api';
import type { FolderData } from './Folders';
import LegacyScopeSelector from './LegacyScopeSelector';
import ScopeSelectorV2 from './ScopeSelectorV2';
import { isScopeV2 } from './scopeTypes';
import type { KnowledgeScope } from './scopeTypes';
export type { KnowledgeScope } from './scopeTypes';
export { scopeKey } from './scopeTypes';
export { scopeValueForMode } from './LegacyScopeSelector';
export function scopeLabel(scope?: KnowledgeScope, folders?: FolderData | null) {
  if (!scope) return tr('全部纪要');
  const parts: string[] = [];
  if (isScopeV2(scope) && scope.mode === 'manual') {
    if (scope.folder_ids.length) parts.push(scope.folder_ids.length + tr('个整文件夹'));
    if (scope.recording_ids.length) parts.push(scope.recording_ids.length + tr('条指定录音'));
    if (scope.exclude_recording_ids.length)
      parts.push(tr('排除') + scope.exclude_recording_ids.length + tr('条'));
    return parts.join(' · ') || tr('未选资料');
  }
  if (!isScopeV2(scope) && scope.recording_ids?.length)
    parts.push(scope.recording_ids.length + tr('条指定录音'));
  if (scope.folder_ids?.length)
    parts.push(
      scope.folder_ids.length === 1
        ? scope.folder_ids[0] === 'unfiled'
          ? tr('未分类')
          : folders?.items.find((item) => item.id === scope.folder_ids![0])?.name ||
            tr('指定文件夹')
        : scope.folder_ids.length + tr('个文件夹'),
    );
  if (scope.date_from || scope.date_to)
    parts.push(
      (scope.date_from || tr('不限起始')) + tr(' 至 ') + (scope.date_to || tr('不限结束')),
    );
  return parts.join(' · ') || tr('全部纪要');
}
function LoadingScopeGate({ close }: { close: () => void }) {
  const pane = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const app = document.querySelector<HTMLElement>('.app-shell'),
      before = {
        inert: app?.inert,
        aria: app?.getAttribute('aria-hidden'),
        overflow: document.body.style.overflow,
      };
    if (app) {
      app.inert = true;
      app.setAttribute('aria-hidden', 'true');
    }
    document.body.style.overflow = 'hidden';
    pane.current?.querySelector('button')?.focus({ preventScroll: true });
    return () => {
      document.body.style.overflow = before.overflow;
      if (app) {
        app.inert = before.inert || false;
        if (before.aria == null) app.removeAttribute('aria-hidden');
        else app.setAttribute('aria-hidden', before.aria);
      }
    };
  }, []);
  return createPortal(
    <div className="sv2-backdrop">
      <MobileSheet dismiss={close}>
        <section
          className="sv2-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('选择纪要范围')}
          ref={pane}
        >
          <div className="sv2-grab" />
          <header>
            <button className="sv2-header-action" onClick={close}>
              {tr('取消')}
            </button>
            <h3>{tr('选择资料')}</h3>
            <span />
          </header>
          <div className="sv2-body">
            <div className="sv2-state" role="status">
              {tr('正在读取资料选择能力…')}
            </div>
          </div>
        </section>
      </MobileSheet>
    </div>,
    document.body,
  );
}
export default function ScopeSelector(props: {
  initial: KnowledgeScope;
  initialFolders?: FolderData | null;
  close: () => void;
  choose: (scope: KnowledgeScope) => void | Promise<void>;
}) {
  const [capability, setCapability] = useState<'loading' | 'v1' | 'v2'>('loading');
  useEffect(() => {
    const controller = new AbortController();
    request<{ scope_selector_versions?: number[] }>('/api/asr/capabilities', {
      signal: controller.signal,
    })
      .then((value) => {
        if (!controller.signal.aborted)
          setCapability(value.scope_selector_versions?.includes(2) ? 'v2' : 'v1');
      })
      .catch(() => {
        if (!controller.signal.aborted) setCapability('v1');
      });
    return () => controller.abort();
  }, []);
  if (capability === 'loading') return <LoadingScopeGate close={props.close} />;
  if (capability === 'v1' && !isScopeV2(props.initial))
    return <LegacyScopeSelector {...props} initial={props.initial} />;
  return <ScopeSelectorV2 {...props} supported={capability === 'v2'} capabilityLoading={false} />;
}

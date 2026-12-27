import { t as tr } from './i18n';
import MobileSheet from './MobileSheet';
import { useId, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { request } from './api';
import { errorMessage } from './session';
export default function Editor({
  id,
  title,
  text,
  kind,
  close,
  saved,
}: {
  id: string;
  title: string;
  text: string;
  kind: 'title' | 'text';
  close: () => void;
  saved: () => void;
}) {
  const [tab, setTab] = useState(kind),
    [titleDraft, setTitleDraft] = useState(title),
    [textDraft, setTextDraft] = useState(text),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    key = useId();
  const titleChanged = titleDraft.trim() !== title.trim(),
    textChanged = textDraft !== text,
    changed = titleChanged || textChanged;
  const invalid = !titleDraft.trim() || (textChanged && !textDraft.trim());
  async function save() {
    if (busy || !changed || invalid) return;
    setBusy(true);
    setError('');
    try {
      await request(`/api/asr/recordings/${encodeURIComponent(id)}`, {
        method: 'PATCH',
        body: JSON.stringify({
          ...(titleChanged ? { title: titleDraft.trim() } : {}),
          ...(textChanged ? { edited_text: textDraft } : {}),
        }),
      });
      saved();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="sheet-backdrop">
      <MobileSheet dismiss={close} blocked={busy} dirty={changed}>
        <section
          className="native-sheet editor-sheet"
          role="dialog"
          aria-modal="true"
          aria-label={tr('编辑录音')}
        >
          <header>
            <button className="text-button" disabled={busy} onClick={close}>
              {tr('取消')}
            </button>
            <h2>{tr('编辑录音')}</h2>
            <button
              className="text-button"
              disabled={busy || !changed || invalid}
              onClick={() => void save()}
            >
              {busy ? <LoaderCircle className="spin" size={17} /> : tr('保存')}
            </button>
          </header>
          <div className="sheet-content">
            <div
              className="native-segment editor-tabs"
              role="tablist"
              aria-label={tr('编辑内容')}
              onKeyDown={(event) => {
                if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key) || busy) return;
                event.preventDefault();
                const next =
                  event.key === 'Home'
                    ? 'title'
                    : event.key === 'End'
                      ? 'text'
                      : tab === 'title'
                        ? 'text'
                        : 'title';
                setTab(next);
                event.currentTarget
                  .querySelector<HTMLButtonElement>(`[data-kind="${next}"]`)
                  ?.focus({ preventScroll: true });
              }}
            >
              {(['title', 'text'] as const).map((value) => (
                <button
                  id={key + '-' + value}
                  key={value}
                  data-kind={value}
                  type="button"
                  role="tab"
                  disabled={busy}
                  tabIndex={tab === value ? 0 : -1}
                  aria-selected={tab === value}
                  aria-controls={key + '-panel-' + value}
                  onClick={() => setTab(value)}
                >
                  {value === 'title' ? tr('录音标题') : tr('文本稿')}
                </button>
              ))}
            </div>
            <div
              id={key + '-panel-title'}
              role="tabpanel"
              aria-labelledby={key + '-title'}
              hidden={tab !== 'title'}
            >
              <p className="hotword-description">
                {tr('手动修改的标题会保留，不会被 AI 自动生成的标题覆盖。')}
              </p>
              <input
                aria-label={tr('录音标题')}
                disabled={busy}
                value={titleDraft}
                onChange={(e) => setTitleDraft(e.target.value)}
                maxLength={256}
              />
            </div>
            <div
              id={key + '-panel-text'}
              role="tabpanel"
              aria-labelledby={key + '-text'}
              hidden={tab !== 'text'}
            >
              <p className="hotword-description">
                {tr(
                  '编辑稿独立保存。原始转写、词句时间和已生成纪要保持保留；编辑不会自动改写纪要或对话。',
                )}
              </p>
              <textarea
                aria-label={tr('编辑文本稿内容')}
                disabled={busy}
                value={textDraft}
                onChange={(e) => setTextDraft(e.target.value)}
                maxLength={200000}
              />
            </div>
            {error && (
              <div className="alert" role="alert">
                {error}
              </div>
            )}
          </div>
        </section>
      </MobileSheet>
    </div>
  );
}

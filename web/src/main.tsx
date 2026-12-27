import { t as tr } from './i18n';
import { loadInstallation } from './installation';
import { locale, language } from './i18n';
document.documentElement.lang = locale;
document.title = language === 'en' ? 'Glean · Voice notes' : tr('拾臻 · Glean');
import React from 'react';
import ReactDOM from 'react-dom/client';
import App from './App';
import SharedArticle from './SharedArticle';
import { initializeFontSize } from './FontSizeControl';
import './style.css';
import './tokens.css';
import './RecordingSources.css';
import './RecordingDesktop.css';
initializeFontSize();
const share = location.pathname.match(/^\/s\/([^/]+)\/?$/);
if (share) {
  for (const [name, content] of [
    ['robots', 'noindex, nofollow'],
    ['referrer', 'no-referrer'],
  ]) {
    const meta = document.createElement('meta');
    meta.name = name;
    meta.content = content;
    document.head.append(meta);
  }
}
const root = ReactDOM.createRoot(document.getElementById('root')!);
async function mount() {
  try {
    if (!share) await loadInstallation();
    root.render(
      <React.StrictMode>{share ? <SharedArticle token={share[1]} /> : <App />}</React.StrictMode>,
    );
  } catch {
    root.render(
      <main className="loading-page">
        <div>
          <p>{tr('暂时无法连接到 Glean。')}</p>
          <button className="button" onClick={mount}>
            {tr('重试')}
          </button>
        </div>
      </main>,
    );
  }
}
void mount();

import { Languages } from 'lucide-react';
import { chooseLanguage, language } from './i18n';
import { useState } from 'react';

export default function LanguageSwitch({ disabled = false }: { disabled?: boolean }) {
  const [error, setError] = useState(false);
  const target = language === 'zh' ? 'en' : 'zh';
  return (
    <>
      <button
        type="button"
        className="language-switch"
        lang={target}
        disabled={disabled}
        onClick={() => setError(!chooseLanguage(target))}
      >
        <Languages size={17} />
        {target === 'zh' ? '简体中文' : 'English'}
      </button>
      {error && <small role="alert">Please allow site storage. 请允许网站保存偏好。</small>}
    </>
  );
}

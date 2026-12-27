import { t as tr } from './i18n';
import { cloneElement, useCallback, useRef } from 'react';
import type { ReactElement, Ref } from 'react';
import { useMobileSheetDismiss } from './mobileGestures';
import { useNativeDialog } from './NativeDialog';
type ElementProps = { ref?: Ref<HTMLElement> };
export default function MobileSheet({
  children,
  dismiss,
  blocked = false,
  dirty = false,
  warning,
  active = true,
  beforeDismiss,
}: {
  children: ReactElement<ElementProps>;
  dismiss: () => void;
  blocked?: boolean;
  dirty?: boolean;
  warning?: string;
  active?: boolean;
  beforeDismiss?: () => boolean | Promise<boolean>;
}) {
  const root = useRef<HTMLElement | null>(null),
    dialogs = useNativeDialog(),
    original = children.props.ref;
  const attach = useCallback(
    (el: HTMLElement | null) => {
      root.current = el;
      if (typeof original === 'function') original(el);
      else if (original) (original as { current: HTMLElement | null }).current = el;
    },
    [original],
  );
  useMobileSheetDismiss(root, active, dismiss, {
    blocked,
    beforeDismiss:
      dirty || beforeDismiss
        ? async () => {
            if (beforeDismiss && !(await beforeDismiss())) return false;
            if (!dirty) return true;
            return dialogs.confirm({
              title: tr('关闭这个面板？'),
              body: warning || tr('还有未保存的修改，关闭会放弃这些修改。'),
              confirmText: tr('确认关闭'),
            });
          }
        : undefined,
  });
  return (
    <>
      {cloneElement(children, { ref: attach })}
      {dialogs.dialog}
    </>
  );
}

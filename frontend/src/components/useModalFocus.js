import { useEffect, useRef } from "react";

export function useModalFocus(activeSelector) {
  const activeSelectorRef = useRef(null);
  const returnFocusRef = useRef(null);

  useEffect(() => {
    if (activeSelector) {
      if (!activeSelectorRef.current) {
        returnFocusRef.current = document.activeElement;
      }

      if (activeSelectorRef.current !== activeSelector) {
        activeSelectorRef.current = activeSelector;
        const frame = requestAnimationFrame(() => {
          const modal = document.querySelector(activeSelector);
          const focusTarget = modal?.querySelector("[autofocus]") ||
            modal?.querySelector(
              "input:not([type='hidden']):not(:disabled), " +
              "select:not(:disabled), textarea:not(:disabled)"
            ) || modal?.querySelector(
              "button:not(:disabled), [tabindex]:not([tabindex='-1'])"
            );

          if (modal?.isConnected) {
            focusTarget?.focus({ preventScroll: true });
          }
        });

        return () => cancelAnimationFrame(frame);
      }

      return undefined;
    }

    if (!activeSelectorRef.current) return undefined;

    activeSelectorRef.current = null;
    const returnTarget = returnFocusRef.current;
    returnFocusRef.current = null;
    const frame = requestAnimationFrame(() => {
      if (returnTarget?.isConnected && !returnTarget.disabled) {
        returnTarget.focus({ preventScroll: true });
      }
    });

    return () => cancelAnimationFrame(frame);
  }, [activeSelector]);
}
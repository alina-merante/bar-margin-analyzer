import { useEffect, useMemo, useState } from "react";

export const LOADING_DELAY_MS = 600;

export function useDelayedLoading(
  pending,
  context = null,
  operation = null
) {
  const request = useMemo(
    () => pending ? { context, operation } : null,
    [pending, context, operation]
  );

  const [visibleRequest, setVisibleRequest] = useState(null);

  useEffect(() => {
    if (!request) return;

    const timer = setTimeout(() => {
      setVisibleRequest(request);
    }, LOADING_DELAY_MS);

    return () => clearTimeout(timer);
  }, [request]);

  return request !== null && visibleRequest === request;
}

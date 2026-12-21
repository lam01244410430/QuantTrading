import * as React from "react";

export const ACCOUNT_EVENT_TYPES = ["ready", "order.updated", "order.filled", "bot.event", "risk.halted", "ops.alert"] as const;
export const ACCOUNT_EVENT = "qt:account-event";

/**
 * Opens one event stream and re-broadcasts each event on `window`, so panels can refetch.
 * Events are only refresh hints: polling stays as the fallback and `ready` follows every reconnect.
 */
export function useAccountEventSource(url = "/api/events") {
  React.useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource(url);
    const forward = (event: Event) =>
      window.dispatchEvent(new CustomEvent(ACCOUNT_EVENT, { detail: event.type }));
    for (const type of ACCOUNT_EVENT_TYPES) source.addEventListener(type, forward);
    return () => source.close();
  }, [url]);
}

export function useAccountEvents(onEvent: (type: string) => void) {
  React.useEffect(() => {
    const listener = (event: Event) => onEvent((event as CustomEvent<string>).detail);
    window.addEventListener(ACCOUNT_EVENT, listener);
    return () => window.removeEventListener(ACCOUNT_EVENT, listener);
  }, [onEvent]);
}

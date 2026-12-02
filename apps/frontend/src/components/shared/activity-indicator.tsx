"use client";

import * as React from "react";
import { Loader2 } from "lucide-react";

/**
 * Shows that the app is working whenever an action is sent to the backend
 * (any POST / PUT / PATCH / DELETE), so a click never looks like nothing happened.
 * Background refreshes (GET polling) are ignored so the bar doesn't flicker.
 */

let actionsInFlight = 0;
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((listener) => listener());

function installFetchTracker() {
  if (typeof window === "undefined") return;
  const win = window as typeof window & { __resumeforgeFetchTracked?: boolean };
  if (win.__resumeforgeFetchTracked) return;
  win.__resumeforgeFetchTracked = true;

  const originalFetch = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    const method = (init?.method || (input instanceof Request ? input.method : "GET")).toUpperCase();
    const isAction = method !== "GET" && method !== "HEAD" && method !== "OPTIONS";
    if (isAction) {
      actionsInFlight += 1;
      notify();
    }
    try {
      return await originalFetch(input, init);
    } finally {
      if (isAction) {
        actionsInFlight = Math.max(0, actionsInFlight - 1);
        notify();
      }
    }
  };
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function ActivityIndicator() {
  React.useEffect(installFetchTracker, []);
  const running = React.useSyncExternalStore(subscribe, () => actionsInFlight, () => 0);

  // Wait a moment before showing, so instant requests don't flash the indicator.
  const [visible, setVisible] = React.useState(false);
  React.useEffect(() => {
    if (running === 0) {
      setVisible(false);
      return;
    }
    const timer = window.setTimeout(() => setVisible(true), 150);
    return () => window.clearTimeout(timer);
  }, [running]);

  if (!visible) return null;
  return (
    <>
      <div className="fixed inset-x-0 top-0 z-[100] h-0.5 overflow-hidden bg-primary/20" role="progressbar" aria-label="Working">
        <div className="h-full w-1/3 bg-primary animate-[activity-slide_1.1s_ease-in-out_infinite]" />
      </div>
      <div
        className="fixed bottom-4 right-4 z-[100] flex items-center gap-2 rounded-full border bg-background px-3 py-1.5 text-xs font-medium shadow-md"
        role="status"
        aria-live="polite"
      >
        <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />
        Working{running > 1 ? ` (${running})` : ""}…
      </div>
      <style>{`@keyframes activity-slide { 0% { transform: translateX(-100%); } 100% { transform: translateX(300%); } }`}</style>
    </>
  );
}

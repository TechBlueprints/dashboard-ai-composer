import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
// The fonts are built into the app (SIL Open Font License, from the
// @fontsource-variable packages): a kiosk must not wait on a font service.
import "@fontsource-variable/outfit";
import "@fontsource-variable/playfair-display";
import "./styles/global.css";

/**
 * Root error boundary — a kiosk must never brick. On a crash, clear the
 * cached feed data (the usual culprit: a stale envelope from an older
 * schema) and reload once; if it crashes again within 10 minutes, show a
 * minimal message instead of reload-looping.
 */
class SelfHealingBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error: unknown) {
    console.error("Dashboard crashed:", error);
    const pause = 10 * 60 * 1000;
    const last = Number(sessionStorage.getItem("crash-reload-at") || 0);
    const wait = Math.min(pause, Math.max(0, last + pause - Date.now()));
    window.setTimeout(() => {
      sessionStorage.setItem("crash-reload-at", String(Date.now()));
      try {
        for (let i = localStorage.length - 1; i >= 0; i--) {
          const key = localStorage.key(i);
          if (key && key.startsWith("feed:")) localStorage.removeItem(key);
        }
      } catch {
        /* ignore */
      }
      window.location.reload();
    }, wait);
  }

  render() {
    if (this.state.failed) {
      return (
        <div className="app-loading">
          <div className="app-loading-text">Dashboard error — recovering…</div>
        </div>
      );
    }
    return this.props.children;
  }
}

// Idle-hide the cursor: it reappears on any mouse movement and hides again
// after a few seconds of stillness. Kiosks never move the mouse, so it stays
// hidden there; a desktop browser always shows it when you reach for it.
(() => {
  const IDLE_MS = 4000;
  let timer: number | undefined;
  const hide = () => document.body.classList.add("cursor-idle");
  const wake = () => {
    document.body.classList.remove("cursor-idle");
    clearTimeout(timer);
    timer = window.setTimeout(hide, IDLE_MS);
  };
  window.addEventListener("mousemove", wake);
  timer = window.setTimeout(hide, IDLE_MS);
})();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <SelfHealingBoundary>
      <App />
    </SelfHealingBoundary>
  </StrictMode>,
);

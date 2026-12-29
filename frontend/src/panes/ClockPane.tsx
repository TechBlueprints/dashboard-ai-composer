/** Clock — large date/time display. No feeds. */

import { useEffect, useState } from "react";

export function ClockPane() {
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(timer);
  }, []);

  const time = now.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  });
  const date = now.toLocaleDateString([], {
    weekday: "long",
    month: "long",
    day: "numeric",
  });

  return (
    <div className="pane clock-pane">
      <div className="clock-time serif">{time}</div>
      <div className="clock-date">{date}</div>
      <style>{`
        .clock-pane { align-items: center; justify-content: center; text-align: center; }
        .clock-time { font-size: 7vh; font-weight: 600; line-height: 1.1; }
        .clock-date { font-size: 2.2vh; color: var(--text-secondary); margin-top: 1vh; }
      `}</style>
    </div>
  );
}

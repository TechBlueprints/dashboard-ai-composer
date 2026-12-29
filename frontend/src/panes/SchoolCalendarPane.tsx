/**
 * School calendar — school-day banner, current term / next break countdown,
 * and upcoming events (ported from canvas/welcome.html updateSchoolDayBanner).
 * Feed: school-calendar (school_calendar.py get_dashboard_data()).
 */

import { useFeed } from "../lib/useFeed";

interface CalendarEvent {
  title?: string;
  date?: string; // YYYY-MM-DD
  all_day?: boolean;
  days_until?: number;
}

interface NoSchoolDay {
  title?: string;
  date?: string;
  /** A break's last day; the same day for a day off. */
  end_date?: string;
}

interface SchoolCalendarData {
  term_dates?: { title?: string; date?: string; type?: string }[];
  no_school_days?: NoSchoolDay[];
  upcoming_events?: CalendarEvent[];
  school_year_start?: string | null;
  school_year_end?: string | null;
  next_no_school?: NoSchoolDay | null;
  days_until_break?: number | null;
  current_term_start?: string | null;
  current_term_end?: string | null;
  is_summer?: boolean;
  error?: string;
}

function localDateStr(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function formatDate(dateStr?: string | null): string {
  if (!dateStr) return "";
  const d = new Date(dateStr + "T00:00:00");
  if (isNaN(d.getTime())) return dateStr;
  return d.toLocaleDateString([], { month: "short", day: "numeric" });
}

function daysUntil(dateStr: string, today: Date): number {
  const target = new Date(dateStr + "T00:00:00");
  return Math.ceil((target.getTime() - today.getTime()) / (24 * 60 * 60 * 1000));
}

/** Port of updateSchoolDayBanner: summer / weekend / holiday / school day. */
function banner(data: SchoolCalendarData, today: Date): {
  emoji: string;
  text: string;
  sub?: string;
  cls: string;
} {
  const todayStr = localDateStr(today);
  const dayOfWeek = today.getDay();

  if (
    data.school_year_end &&
    data.school_year_start &&
    todayStr > data.school_year_end &&
    todayStr < data.school_year_start
  ) {
    const days = daysUntil(data.school_year_start, today);
    return {
      emoji: "☀️",
      text: "Summer Break!",
      sub: days > 0 ? `School starts in ${days}d` : undefined,
      cls: "holiday",
    };
  }
  if (data.is_summer) {
    return { emoji: "☀️", text: "Summer Break!", cls: "holiday" };
  }

  if (dayOfWeek === 0 || dayOfWeek === 6) {
    return { emoji: "🎮", text: "Weekend", cls: "weekend" };
  }

  const todayHoliday = (data.no_school_days ?? []).find(
    (d) => d.date != null && d.date <= todayStr && todayStr <= (d.end_date ?? d.date),
  );
  if (todayHoliday) {
    return {
      emoji: "🎉",
      text: todayHoliday.title ?? "No School",
      cls: "holiday",
    };
  }

  if (data.next_no_school?.date && data.next_no_school.title) {
    const days = daysUntil(data.next_no_school.date, today);
    const dayWord = days === 1 ? "Tomorrow" : `${days}d`;
    return {
      emoji: "📚",
      text: "School Day",
      sub: `${dayWord}: ${data.next_no_school.title}`,
      cls: "school",
    };
  }
  return { emoji: "📚", text: "School Day", cls: "school" };
}

export function SchoolCalendarPane() {
  const cal = useFeed<SchoolCalendarData>("school-calendar");

  if (!cal || cal.error) {
    return (
      <div className="pane">
        <div className="pane-empty">Waiting for school calendar…</div>
      </div>
    );
  }

  const today = new Date();
  const b = banner(cal, today);
  const events = (cal.upcoming_events ?? []).slice(0, 6);

  return (
    <div className="pane school-calendar-pane">
      <div className="pane-title">🏫 School Calendar</div>
      <div className={`sc-banner sc-${b.cls}`}>
        <span className="sc-banner-emoji">{b.emoji}</span>
        <span className="sc-banner-text">{b.text}</span>
        {b.sub && <span className="sc-banner-sub">· {b.sub}</span>}
      </div>
      <div className="sc-stats">
        {cal.days_until_break != null && cal.next_no_school?.title && (
          <div className="sc-stat">
            <div className="sc-stat-value">
              {cal.days_until_break === 0 ? "Today" : `${cal.days_until_break}d`}
            </div>
            <div className="sc-stat-label">until {cal.next_no_school.title}</div>
          </div>
        )}
        {cal.current_term_end && (
          <div className="sc-stat">
            <div className="sc-stat-value">{formatDate(cal.current_term_end)}</div>
            <div className="sc-stat-label">term ends</div>
          </div>
        )}
      </div>
      {events.length > 0 && (
        <div className="sc-events">
          {events.map((e, i) => (
            <div key={`${e.date}-${i}`} className="sc-event">
              <span className="sc-event-date">{formatDate(e.date)}</span>
              <span className="sc-event-title">{e.title}</span>
              {e.days_until != null && (
                <span className="sc-event-days">
                  {e.days_until === 0 ? "today" : `${e.days_until}d`}
                </span>
              )}
            </div>
          ))}
        </div>
      )}
      <style>{`
        .sc-banner {
          display: flex;
          align-items: baseline;
          gap: 0.8vh;
          padding: 0.8vh 1vh;
          border-radius: calc(var(--radius) / 2);
          background: var(--panel-bg);
          border: 1px solid var(--panel-border);
        }
        .sc-holiday { border-color: rgba(255, 137, 6, 0.4); background: rgba(255, 137, 6, 0.1); }
        .sc-weekend { border-color: rgba(127, 90, 240, 0.4); background: rgba(127, 90, 240, 0.1); }
        .sc-banner-emoji { font-size: 2vh; }
        .sc-banner-text { font-size: 1.8vh; font-weight: 600; }
        .sc-banner-sub {
          font-size: 1.4vh;
          color: var(--text-secondary);
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .sc-stats {
          display: flex;
          gap: 1vh;
          margin-top: 1vh;
        }
        .sc-stat {
          flex: 1;
          text-align: center;
          padding: 0.8vh;
          border-radius: calc(var(--radius) / 2);
          background: var(--panel-bg);
        }
        .sc-stat-value {
          font-size: 2.6vh;
          font-weight: 600;
          color: var(--accent-soft);
        }
        .sc-stat-label {
          font-size: 1.2vh;
          color: var(--text-secondary);
          margin-top: 0.2vh;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .sc-events {
          flex: 1;
          min-height: 0;
          overflow: hidden;
          margin-top: 1vh;
          display: flex;
          flex-direction: column;
          gap: 0.6vh;
        }
        .sc-event {
          display: flex;
          align-items: baseline;
          gap: 1vh;
          font-size: 1.5vh;
        }
        .sc-event-date {
          flex-shrink: 0;
          width: 7vh;
          color: var(--accent-soft);
          font-weight: 600;
        }
        .sc-event-title {
          flex: 1;
          min-width: 0;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .sc-event-days {
          flex-shrink: 0;
          font-size: 1.2vh;
          color: var(--text-secondary);
        }
      `}</style>
    </div>
  );
}

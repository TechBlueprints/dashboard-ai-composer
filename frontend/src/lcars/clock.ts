/**
 * The time the LCARS screen goes by. &at=HH:MM on the address holds the
 * clock at that time of today, to look at how the screen is at another
 * hour (a full plan in the morning, nothing left at night).
 */

const AT = (() => {
  const m = new URLSearchParams(window.location.search).get("at")?.match(/^(\d{1,2}):(\d{2})$/);
  return m ? { h: Number(m[1]), m: Number(m[2]) } : null;
})();

export function nowDate(): Date {
  const d = new Date();
  if (AT) d.setHours(AT.h, AT.m, 0, 0);
  return d;
}

/**
 * A message over the whole display ("message" feed, server/providers/screen_message.py),
 * in the frame of the display's look, in its colours (looks/index.ts; LCARS's
 * is lcars/MessageFrame). One
 * that an LLM is still writing comes in as it is written; until its first
 * word the display says that it is being written. One that was sent
 * whole is typed out a word at a time, in letters as large as fit, and then
 * left standing until its time is up. The first display is the touchscreen:
 * its Dismiss button takes the message away on every display, and a touch
 * anywhere else does nothing.
 *
 * The typing is a console's in the end credits of Star Trek: Picard, season 3
 * (the studio's reel, 1:38 to 1:41, vimeo.com/799322157): tall capitals,
 * whole words appearing one after another, about three a second, not letters;
 * the first sentence standing alone for about a second before the next
 * begins, as each line does here. Its red and amber were drawn too until
 * 2026-12-27, when the owner found the colours were not the theme's own.
 */

import { Suspense, useEffect, useLayoutEffect, useRef, useState } from "react";
import "@fontsource-variable/antonio";
import { useFeed } from "./lib/useFeed";
import { LOOKS, type LookMessageProps } from "./looks";
import "./ScreenMessage.css";

/** The frame where no look can draw one: the words on a dark display. */
function PlainFrame({ data, sender, onDismiss, children }: LookMessageProps) {
  return (
    <div className="message-plain">
      {sender && <div className="message-plain-sender">{sender}</div>}
      <div className="message-words">{children ?? <div className="sm-box"><div className="sm-words">{data.text}</div></div>}</div>
      {onDismiss && <button type="button" className="message-plain-dismiss" onClick={onDismiss}>Dismiss</button>}
    </div>
  );
}

/** The frame a look draws a message in, and its colours: the layout's
 *  (`theme`), or those the address asks for (&theme=). */
export function messageFrame(look?: string, theme?: string) {
  const asked = new URLSearchParams(window.location.search).get("theme");
  const themes = (look && LOOKS[look]?.themes) || [];
  return { Frame: (look && LOOKS[look]?.MessageFrame) || PlainFrame, colours: themes.find((name) => name === asked) ?? theme };
}

interface MessageData {
  id: string;
  text: string;
  /** When its first word comes and when it goes, in ms since 1970. */
  starts: number;
  until: number;
  /** Whose words these are, and whether that is a person or an LLM. */
  sender?: string;
  person?: boolean;
  /** On one that was written in sight, when its last word came. */
  ended?: number;
  /** Only on one that is written in sight: it is coming but has no word yet,
   *  more is coming, it is whole, or it stopped before its end (with no text: before its first word). */
  streamed?: "waiting" | "growing" | "done" | "broken";
}

/** What a display says in place of a text that is not there yet, or never came. */
const BEING_WRITTEN = "A message is being written";
const NEVER_CAME = "No message came";

/** The words to draw, and their state for the look's frame. They have an id of
 *  their own while they stand in for the message, so that it begins afresh,
 *  in its largest letters. */
function wordsOf({ id, text, streamed }: MessageData): { id: string; text: string; state?: "growing" | "done" | "broken" } {
  if (streamed === "waiting") return { id: `${id}-waiting`, text: BEING_WRITTEN, state: "growing" };
  if (streamed === "broken" && !text) return { id: `${id}-none`, text: NEVER_CAME, state: "done" };
  return { id, text, state: streamed };
}

const WORD_MS = 340;
/** How long a line stands before the next one begins. */
const LINE_MS = 1100;
/** Lines stay as they were written unless breaking them makes the letters this much larger. */
const WORTH_BREAKING = 1.4;
/** And a word stays whole unless breaking it does so by this much: a web address, not "Dinner!". */
const WORTH_SPLITTING = 3;

/** The lines' words, each with when it comes, in ms from the start. */
function schedule(text: string): { word: string; at: number }[][] {
  let at = 0;
  return text.split("\n").map((line, i) => {
    if (i) at += LINE_MS;
    return line.split(" ").map((word) => ({ word, at: (at += WORD_MS) - WORD_MS }));
  });
}
const lastWord = (text: string) => Math.max(...schedule(text).flat().map((w) => w.at));

/** The largest letters, in px, with which the words stand inside their box. */
function fit(box: HTMLElement, words: HTMLElement): void {
  const largest = () => {
    let low = 8;
    let high = box.clientHeight;
    while (high - low > 1) {
      const size = (low + high) / 2;
      words.style.fontSize = `${size}px`;
      if (words.scrollWidth <= box.clientWidth && words.offsetHeight <= box.clientHeight) low = size;
      else high = size;
    }
    words.style.fontSize = `${low}px`;
    return low;
  };
  words.style.whiteSpace = "normal";
  words.style.overflowWrap = "anywhere";
  let broken = largest();
  words.style.overflowWrap = "normal";
  const whole = largest();
  if (broken > whole * WORTH_SPLITTING) words.style.overflowWrap = "anywhere";
  else broken = whole;
  words.style.whiteSpace = "nowrap";
  if (broken > largest() * WORTH_BREAKING) {
    words.style.whiteSpace = "normal";
    words.style.fontSize = `${broken}px`;
  }
}

/** `look`: the look whose frame it stands in (looks/index.ts), `theme`:
 *  that look's colours for today. */
export function ScreenMessage({ display = 1, look, theme }: { display?: number; look?: string; theme?: string }) {
  const message = useFeed<MessageData>("message");
  const [gone, setGone] = useState<string | null>(null);
  const [now, setNow] = useState(Date.now);
  const live = message !== null && message.id !== gone && now < message.until;

  // Often enough for the words while they come, then for the seconds left
  useEffect(() => {
    if (!message || message.id === gone) return;
    if (look) void LOOKS[look]?.preloadMessage?.(); // here before its first word is due
    let timer = 0;
    const typed = message.streamed ? 0 : message.starts + lastWord(message.text);
    const tick = () => {
      const t = Date.now();
      setNow(t);
      if (t < message.until) timer = window.setTimeout(tick, t <= typed ? 40 : 500);
    };
    tick();
    return () => window.clearTimeout(timer);
  }, [message, gone, look]);

  // One written in sight has no moment to wait for: its words are here
  if (!live || (!message.streamed && now < message.starts)) return null;

  const dismiss = () => {
    setGone(message.id);
    void fetch("/api/message", { method: "POST", headers: { "X-Dashboard-Action": "message" } }).catch(() => {});
  };
  const { Frame: MessageFrame, colours } = messageFrame(look, theme);
  const { id, ...words } = wordsOf(message);
  return (
    <div className="message-over" role="alert" aria-label={words.text}
      onPointerDown={(e) => e.stopPropagation()} onTouchStart={(e) => e.stopPropagation()}>
      <Suspense fallback={null}>
        <MessageFrame id={id} data={words} display={display}
          sender={message.sender} person={message.person} time={words.state === "growing" ? undefined : {
            total: Math.round((message.until - (message.ended ?? message.starts)) / 1000),
            left: Math.ceil((message.until - now) / 1000),
          }}
          theme={colours} onDismiss={display === 1 ? dismiss : undefined}>
          {!message.streamed && <TypedWords key={message.id} message={message} now={now} />}
        </MessageFrame>
      </Suspense>
    </div>
  );
}

function TypedWords({ message, now }: { message: MessageData; now: number }) {
  const box = useRef<HTMLDivElement>(null);
  const words = useRef<HTMLDivElement>(null);

  useLayoutEffect(() => {
    const refit = () => box.current && words.current && fit(box.current, words.current);
    refit();
    // Another room, or the letters' own font has come after the first drawing
    const seen = new ResizeObserver(refit);
    if (box.current) seen.observe(box.current);
    document.fonts.addEventListener("loadingdone", refit);
    return () => {
      seen.disconnect();
      document.fonts.removeEventListener("loadingdone", refit);
    };
  }, []);

  return (
    <div className="sm-box" ref={box}>
      {/* Every word has its place from the start, so none moves as they come */}
      <div className="sm-words" ref={words}>
        {schedule(message.text).map((line, i) => (
          <div key={i}>
            {line.map(({ word, at }, j) => (
              <span key={j} className={now >= message.starts + at ? "" : "to-come"}>{j ? ` ${word}` : word}</span>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

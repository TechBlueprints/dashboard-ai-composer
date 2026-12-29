/**
 * RotationSlot — rotation members (panes or groups) sharing one slot,
 * cycled by dwell time with a cross-fade. Swiping (touch) advances manually
 * and restarts the dwell timer.
 */

import { useEffect, useRef, useState } from "react";
import type { Rotation, RotationMember } from "./types";
import { PaneHost } from "../panes/registry";
import { GroupBox } from "./GroupBox";

const SWIPE_MIN_PX = 60;
const SWIPE_MAX_MS = 600;

function MemberContent({ member }: { member: RotationMember }) {
  if (member.pane) return <PaneHost name={member.pane} />;
  if (member.group)
    return <GroupBox panes={member.group} direction={member.direction} />;
  return null;
}

export function RotationSlot({ rotation }: { rotation: Rotation }) {
  const [index, setIndex] = useState(0);
  const [cycle, setCycle] = useState(0); // bump to restart the dwell timer
  const touchStart = useRef<{ x: number; t: number } | null>(null);

  const members = rotation.members ?? [];
  const count = members.length;

  useEffect(() => {
    if (count < 2) return;
    const timer = window.setInterval(
      () => setIndex((i) => (i + 1) % count),
      rotation.dwellSeconds * 1000,
    );
    return () => clearInterval(timer);
  }, [count, rotation.dwellSeconds, cycle]);

  const advance = (delta: number) => {
    setIndex((i) => (i + delta + count) % count);
    setCycle((c) => c + 1);
  };

  // Swipes over a rotation slot advance the slot only — stopPropagation
  // keeps them from also advancing the layout's state ring.
  const onTouchStart = (e: React.TouchEvent) => {
    e.stopPropagation();
    touchStart.current = { x: e.touches[0].clientX, t: Date.now() };
  };
  const onTouchEnd = (e: React.TouchEvent) => {
    e.stopPropagation();
    const start = touchStart.current;
    touchStart.current = null;
    if (!start) return;
    const dx = e.changedTouches[0].clientX - start.x;
    const dt = Date.now() - start.t;
    if (Math.abs(dx) >= SWIPE_MIN_PX && dt <= SWIPE_MAX_MS) {
      advance(dx < 0 ? 1 : -1);
    }
  };

  return (
    <div
      className="rotation-slot"
      onTouchStart={onTouchStart}
      onTouchEnd={onTouchEnd}
    >
      {members.map((member, i) => (
        <div
          key={i}   // all of them are drawn, in this order; two may be alike
          className="rotation-member"
          style={{
            opacity: i === index % count ? 1 : 0,
            pointerEvents: i === index % count ? "auto" : "none",
          }}
        >
          <MemberContent member={member} />
        </div>
      ))}
    </div>
  );
}

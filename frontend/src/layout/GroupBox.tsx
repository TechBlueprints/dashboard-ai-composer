/**
 * GroupBox — several panes packed together as one composed unit (the LLM's
 * "subpane"). Uses the same packer as the top level, recursing into this
 * box's own measured pixel size so aspect decisions stay physical.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { pack, type PackItem } from "./packer";
import { paneConstraints } from "./constraints";
import type { GroupMember } from "./types";
import { PaneHost } from "../panes/registry";

/** Normalize a group member to {name, weight}. Unspecified weight = 1. */
function memberSpec(member: GroupMember): { name: string; weight: number } {
  if (typeof member === "string") return { name: member, weight: 1 };
  return { name: member.pane, weight: member.weight ?? 1 };
}

export function useElementSize(): [
  React.RefObject<HTMLDivElement | null>,
  { width: number; height: number },
] {
  const ref = useRef<HTMLDivElement | null>(null);
  const [size, setSize] = useState({ width: 0, height: 0 });

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver((entries) => {
      const entry = entries[0];
      if (!entry) return;
      const { width, height } = entry.contentRect;
      setSize((prev) =>
        Math.abs(prev.width - width) > 1 || Math.abs(prev.height - height) > 1
          ? { width, height }
          : prev,
      );
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);

  return [ref, size];
}

export function GroupBox({
  panes,
  direction,
}: {
  panes: GroupMember[];
  direction?: "column" | "row";
}) {
  const [ref, size] = useElementSize();
  const specs = useMemo(() => panes.map(memberSpec), [panes]);

  const rects = useMemo(() => {
    const items: PackItem[] = specs.map(({ name, weight }) => ({
      key: name,
      ...paneConstraints(name),
      weight,
    }));
    // "column" = items stacked top-to-bottom (row cuts); "row" = side by side
    const force =
      direction === "column" ? "rows" : direction === "row" ? "columns" : undefined;
    return pack(items, size.width || 1, size.height || 1, force);
  }, [specs, direction, size.width, size.height]);

  return (
    <div ref={ref} className="group-box">
      {specs.map(({ name }) => {
        const rect = rects.get(name);
        if (!rect) return null;
        return (
          <div
            key={name}
            className="packed-slot"
            style={{
              left: `${rect.x * 100}%`,
              top: `${rect.y * 100}%`,
              width: `${rect.w * 100}%`,
              height: `${rect.h * 100}%`,
            }}
          >
            <PaneHost name={name} />
          </div>
        );
      })}
    </div>
  );
}

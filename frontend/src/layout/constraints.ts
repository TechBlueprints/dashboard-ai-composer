/**
 * Slot constraints from the pane catalog — the packer's facts.
 *
 * The catalogue is the one the server's layout LLM prompts from (this
 * tree's catalog.json and the deployment's own panes), so the model's budget
 * arithmetic and the client's geometry always agree.
 */

import { CATALOGUE } from "../panes/catalogue";
import type { Aspect, PackItem } from "./packer";
import type { CatalogEntry, GroupMember, Slot } from "./types";

/** Pane name of a group member (bare string or {pane}). */
function memberName(member: GroupMember): string {
  return typeof member === "string" ? member : member.pane;
}

const CATALOG: Map<string, CatalogEntry> = new Map(
  CATALOGUE.map((entry) => [entry.name, entry]),
);

export function catalogEntry(name: string): CatalogEntry | undefined {
  return CATALOG.get(name);
}

export function paneConstraints(name: string): {
  min: number;
  max: number;
  aspect: Aspect;
} {
  const entry = CATALOG.get(name);
  if (!entry) return { min: 0.1, max: 1.0, aspect: "any" };
  return {
    min: entry.size?.min ?? 0.1,
    max: entry.size?.max ?? 1.0,
    aspect: (entry.aspect as Aspect) ?? "any",
  };
}

/** Packer input for a v2 slot (pane | group | rotation). */
export function slotConstraints(slot: Slot, index: number): PackItem {
  const key = `slot-${index}`;
  const weight = slot.weight ?? 1;

  if (slot.pane) {
    return { key, weight, ...paneConstraints(slot.pane) };
  }

  if (slot.group) {
    // A group shows all members at once: min cost is the SUM of member mins
    const members = slot.group.map((m) => paneConstraints(memberName(m)));
    return {
      key,
      weight,
      min: Math.min(1, members.reduce((sum, m) => sum + m.min, 0)),
      max: Math.min(1, members.reduce((sum, m) => sum + m.max, 0)),
      aspect: "any",
    };
  }

  if (slot.rotation) {
    // Members take turns: the slot must fit the LARGEST member
    const costs = slot.rotation.members.map((member) => {
      if (member.pane) return paneConstraints(member.pane);
      const members = (member.group ?? []).map((m) => paneConstraints(memberName(m)));
      return {
        min: Math.min(1, members.reduce((sum, m) => sum + m.min, 0)),
        max: Math.min(1, members.reduce((sum, m) => sum + m.max, 0)),
        aspect: "any" as Aspect,
      };
    });
    return {
      key,
      weight,
      min: Math.max(0.05, ...costs.map((c) => c.min)),
      max: Math.max(0.1, ...costs.map((c) => c.max)),
      aspect: "any",
    };
  }

  return { key, weight, min: 0.05, max: 1.0, aspect: "any" };
}

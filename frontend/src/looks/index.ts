/**
 * The looks: whole-screen designs that draw a layout state in place of its
 * packed slots. A state asks for one by name ("screen": "<look>"), and the
 * page finds it here; nothing outside a look's own folder imports it.
 *
 * This tree's looks are entered by a `look.tsx` in their folder
 * (lcars/look.tsx). A deployment brings its own as
 * deployment/<name>.looks.tsx (deployment/README.md). Each file exports
 * `looks`: name -> Look. A look also has an entry in the catalogue
 * (panes/catalog.json, "looks"), which is what the server checks a layout
 * against (server/providers/layout/catalog.py).
 *
 * A look file is loaded with the page, so it holds no styles and no
 * drawing code of its own: it loads those when its screen is first shown.
 */

import type { ComponentType, ReactNode } from "react";
import type { AskedScreen } from "../lib/askedScreen";

/** What a look's screen is given. */
export interface LookScreenProps {
  /** The display the browser is on: 1 is the main one. */
  display: number;
  /** The layout state that is showing, by its name: a look with a screen for
   *  each tells them apart by it. Left out when no layout asked (/?mock=). */
  state?: string;
  /** The states that take turns with it, itself among them, and how to show
   *  another of them now. None while a state with a `when` is showing. */
  turns?: readonly string[];
  onShow?: (state: string) => void;
  /** The colours the layout asks for today (theme.<look>, through
   *  theme.<look>Until); undefined = the look's own. */
  theme?: string;
  /** The layout's whole theme block, for the look's own settings
   *  (theme.<look><Key>, as its catalogue entry lists them). */
  settings: Record<string, unknown>;
}

/** What a look is given to frame a message over the whole display
 *  (ScreenMessage.tsx). */
export interface LookMessageProps {
  id: string;
  /** The words; `state` only on one that is written in sight. */
  data: { text: string; state?: "growing" | "done" | "broken" };
  /** Whose words these are, where known; `person`: a person's, not an LLM's. */
  sender?: string;
  person?: boolean;
  /** Seconds it stays in all and until it goes by itself, once that is known. */
  time?: { total: number; left: number };
  display: number;
  theme?: string;
  /** Left out on a display nobody can touch. */
  onDismiss?: () => void;
  /** The words of one that was sent whole, already typed out. */
  children?: ReactNode;
}

/** What a look is given of a screen somebody asked for in a sentence
 *  (lib/askedScreen.ts), to draw it and to make it. */
export interface LookAskedProps {
  asked: AskedScreen;
  display: number;
  theme?: string;
  /** The layout's night setting (lib/theme.ts). */
  night?: "auto" | "on" | "off";
  /** Ends it; left out on a display nobody can touch. */
  onClose?: () => void;
}

export interface Look {
  /** Its colour themes, its own first. */
  themes: readonly string[];
  Screen: ComponentType<LookScreenProps>;
  /** Without one, another look's frame or a plain one draws the message. */
  MessageFrame?: ComponentType<LookMessageProps>;
  /** Loads what the message frame needs; called when a message is known
   *  of, so that the frame is here before its first word is due. */
  preloadMessage?: () => unknown;
  /** A screen a model composed: `Asked` draws one, and `AskedMaker` makes
   *  one in the page (it draws nothing that is seen). Both or neither. */
  Asked?: ComponentType<LookAskedProps>;
  AskedMaker?: ComponentType<LookAskedProps>;
}

type LookFile = Record<string, Look>;

function gather(files: Record<string, LookFile>, into: Record<string, Look>) {
  for (const path of Object.keys(files).sort())
    for (const [name, look] of Object.entries(files[path] ?? {}))
      if (!(name in into)) into[name] = look; // the first of a name stands
}

/** Every look the page has: this tree's, then a deployment's. */
export const LOOKS: Record<string, Look> = Object.create(null); // no inherited names: a look is asked for by address
gather(import.meta.glob<LookFile>("../*/look.tsx", { eager: true, import: "looks" }), LOOKS);
gather(import.meta.glob<LookFile>("../deployment/*.looks.tsx", { eager: true, import: "looks" }), LOOKS);

type Theme = Record<string, unknown> | undefined;

/** The colours a layout asks of a look on a day (YYYY-MM-DD): theme.<look>,
 *  through the day theme.<look>Until names if it names one, and nothing
 *  after it (the look then draws its own). */
export function lookTheme(theme: Theme, look: string | undefined, today: string): string | undefined {
  if (!look) return undefined;
  const asked = theme?.[look];
  const until = theme?.[`${look}Until`];
  if (typeof asked !== "string") return undefined;
  return typeof until === "string" && today > until ? undefined : asked;
}

/** The look that draws what covers a whole display whatever state is
 *  showing (a message). `doc`: the layout as this display has it. It is the
 *  layout's theme.look; else the look one of its states is drawn by (a
 *  display in one look gets its message in that look, or plainly if the
 *  look frames none); else, on a display of packed panes only, the first
 *  look that can frame a message. */
export function wholeDisplayLook(
  doc: { theme?: Theme; states?: Record<string, { screen?: string }> } | null | undefined,
): string | undefined {
  const known = (name: unknown): name is string => typeof name === "string" && name in LOOKS;
  if (known(doc?.theme?.look)) return doc?.theme?.look as string;
  const used = Object.values(doc?.states ?? {}).map((state) => state.screen).find(known);
  return used ?? Object.keys(LOOKS).find((name) => LOOKS[name].MessageFrame);
}

/** The look that draws and makes a screen asked for in a sentence: that of
 *  the display's messages if it can, else the first that can. */
export function askedLook(messages: string | undefined): string | undefined {
  return messages && LOOKS[messages]?.Asked ? messages : Object.keys(LOOKS).find((name) => LOOKS[name].Asked);
}

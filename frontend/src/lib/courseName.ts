/** A course's name without what a school adds to every one of them: the grade in front, and the teacher or the
 *  section and the term behind. "7th Grade Science - 3 - S1" is "Science". */
export function courseName(name: string): string {
  return name
    .replace(/(?:\s+-\s+(?:(?!\s-\s).)+)?\s+-\s+(?:YR|S1|S2|Q[1-4])\s*$/i, "")
    .replace(/^\d+(?:st|nd|rd|th) Grade /i, "")
    .trim();
}

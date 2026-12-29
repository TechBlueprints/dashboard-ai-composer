/** Words that come from outside, as the page writes them.
 *
 *     node --test "frontend/tests/*.test.ts"     (Node 22.18 or later)
 */
import assert from "node:assert/strict";
import test from "node:test";

import { courseName } from "../src/lib/courseName.ts";
import { cssUrl } from "../src/lib/cssUrl.ts";

test("a course is called by its name, not by its section, its teacher or its term", () => {
  for (const [from, to] of [
    ["7th Grade Science - 3 - S1", "Science"],
    ["Art - Smith-Jones - S2", "Art"],
    ["Pre-Algebra - S1", "Pre-Algebra"],
    ["Pre-AP English 1", "Pre-AP English 1"],
    ["Shop - YR", "Shop"],
    ["Health - Safety", "Health - Safety"],
    ["8th Grade - S1", "8th Grade"],
  ]) assert.equal(courseName(from), to);
});

test("a picture's address may have an apostrophe or a quotation mark in it", () => {
  assert.equal(cssUrl("https://pictures.example/Bishop's Gate.jpg"), `url("https://pictures.example/Bishop's Gate.jpg")`);
  assert.equal(cssUrl('https://pictures.example/a"b.jpg'), 'url("https://pictures.example/a\\"b.jpg")');
});

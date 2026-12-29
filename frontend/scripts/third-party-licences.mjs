// Writes public/third-party-licences.txt: whose work is built into the page, and on what terms.
//
//   cd frontend && npm ci && node scripts/third-party-licences.mjs
//
// It is every package the page's own `dependencies` bring along, by package-lock.json, with the
// text each was sent with. Vite puts the file beside the built page, so a dashboard has it too.
// Run it again when a dependency is added or changes. It stops if one has no licence, or one the
// owner has ruled out (GPL of any kind).
import { mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const lock = JSON.parse(readFileSync(join(root, "package-lock.json"), "utf8")).packages;
const all = Object.entries(lock).filter(([path, p]) => path && !p.dev && !p.optional && !p.peer);

const parts = all.map(([path, { version, license }]) => {
  const name = path.replace(/^.*node_modules\//, "");
  const folder = join(root, path);
  const its = JSON.parse(readFileSync(join(folder, "package.json"), "utf8"));
  const terms = license ?? its.license;
  if (!terms || /GPL/i.test(terms)) throw new Error(`${name}: ${terms ?? "no licence"}`);
  const file = readdirSync(folder).find((f) => /^(licen[cs]e|copying)/i.test(f));
  const author = typeof its.author === "string" ? its.author : its.author?.name;
  const text = file ? readFileSync(join(folder, file), "utf8").trim() : `(The package has no text of its licence.${author ? ` Its author: ${author.replace(/ *<.*/, "")}.` : ""})`;
  return { name, version, terms, text };
});
parts.sort((a, b) => (a.name < b.name ? -1 : 1));

mkdirSync(join(root, "public"), { recursive: true });
writeFileSync(
  join(root, "public", "third-party-licences.txt"),
  `The dashboard's page is built with the work of others, on these terms.
Written by frontend/scripts/third-party-licences.mjs; do not edit by hand.

${parts.map((p) => `${p.name} ${p.version}: ${p.terms}`).join("\n")}

${parts.map((p) => `${"=".repeat(78)}\n${p.name} ${p.version}: ${p.terms}\n\n${p.text}`).join("\n\n")}
`,
);
console.log(`${parts.length} packages: ${[...new Set(parts.map((p) => p.terms))].join(", ")}; without a text: ${parts.filter((p) => p.text.startsWith("(The package")).map((p) => p.name).join(", ") || "none"}`);

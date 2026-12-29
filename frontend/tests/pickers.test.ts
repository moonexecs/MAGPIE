// Pins the native pickers' reply shape: /api/pick-folder and /api/pick-cookie-file
// answer { path: string | null }. The Image Ripper once read `folder`, so its Browse… never
// kept the chosen folder. Run: node --test frontend/tests/pickers.test.ts
import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { pickedPath } from "../src/pickShape.ts";

const SRC = join(import.meta.dirname, "..", "src");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((n) => {
    const p = join(dir, n);
    return statSync(p).isDirectory() ? sources(p) : /\.(ts|tsx)$/.test(n) ? [p] : [];
  });
}

test("the reply's path is read; cancel and other shapes give null", () => {
  assert.equal(pickedPath({ path: "D:\\Clips" }), "D:\\Clips");
  assert.equal(pickedPath({ path: null }), null);
  assert.equal(pickedPath({ path: "" }), null);
  assert.equal(pickedPath({ folder: "D:\\Clips" }), null);      // the old Ripper bug: no such field
  assert.equal(pickedPath(null), null);
  assert.equal(pickedPath("D:\\Clips"), null);
});

test("only pickers.ts calls the picker routes", () => {
  const offenders = sources(SRC)
    .filter((p) => !/[\\/]pickers\.ts$/.test(p) && !/[\\/]pickShape\.ts$/.test(p))
    .filter((p) => /\/api\/pick-(folder|cookie-file)/.test(readFileSync(p, "utf8")));
  assert.deepEqual(offenders, []);
});

test("pickers.ts reads every reply through pickedPath", () => {
  const text = readFileSync(join(SRC, "pickers.ts"), "utf8");
  const calls = text.match(/api<[^>]*>\("\/api\/pick-[a-z-]+"/g) ?? [];
  assert.equal(calls.length, 2);
  assert.equal((text.match(/pickedPath\(await api/g) ?? []).length, 2);
  assert.ok(!/\.folder\b/.test(text));
});

test("nothing reads a .folder field from a picker reply anywhere", () => {
  for (const p of sources(SRC)) {
    const t = readFileSync(p, "utf8");
    assert.ok(!/r\.folder\b/.test(t), `${p} reads r.folder`);
  }
});

// The native folder / file dialogs (desktop window only). Every tab and page goes
// through these, so the reply's shape is read in one place (pickShape.ts).

import { api } from "./api";
import { pickedPath } from "./pickShape";

/** The folder dialog, starting at `start` (or the download folder). null = cancelled. */
export async function chooseFolder(start?: string | null): Promise<string | null> {
  return pickedPath(await api<unknown>("/api/pick-folder", start ? { start } : {}));
}

/** The Open dialog for a cookies.txt file (only its path comes back). null = cancelled. */
export async function chooseCookieFile(): Promise<string | null> {
  return pickedPath(await api<unknown>("/api/pick-cookie-file", {}));
}

// The answer of MAGPIE's native pickers (after the Image Ripper read `folder`
// from a reply that only has `path`, so its Browse… never kept the chosen folder).
//
//   POST /api/pick-folder        -> { path: string | null }   (null = the dialog was cancelled)
//   POST /api/pick-cookie-file   -> { path: string | null }
//
// backend/magpie/app.py api_pick_folder / api_pick_cookie_file send exactly this, and
// backend/tests/test_svg_convert.py pins it from the server side. Every tab calls the dialogs
// through pickers.ts (chooseFolder, chooseCookieFile), which reads the reply with pickedPath() below; frontend/tests/pickers.test.ts
// fails if any file calls a picker route directly or reads another field.

export type PickResult = { path: string | null };

/** The chosen path, or null when cancelled (or the reply isn't the expected shape). */
export function pickedPath(r: unknown): string | null {
  if (!r || typeof r !== "object") return null;
  const p = (r as { path?: unknown }).path;
  return typeof p === "string" && p.length > 0 ? p : null;
}

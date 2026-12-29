// Talking to MAGPIE's local server.
//
// Every /api call sends the per-launch token (read from the <meta> tag the
// server put into index.html) in the X-MAGPIE-Token header. The session
// cookie goes along automatically. See backend/magpie/security.py.

import type { ApiErrorBody } from "./types";

const TOKEN = document.querySelector<HTMLMetaElement>('meta[name="magpie-token"]')?.content ?? "";

export class ApiError extends Error {
  body: ApiErrorBody;
  status: number;
  constructor(status: number, body: ApiErrorBody) {
    super(body.message);
    this.status = status;
    this.body = body;
  }
}

/**
 * A reply that isn't MAGPIE's JSON error: the security check's 403
 * ("Forbidden: …") means this window's session is gone, e.g. after MAGPIE restarted behind it.
 * Say what to do instead of showing the raw text; the raw text stays in `detail`.
 */
export function plainError(status: number, text: string): ApiErrorBody {
  const raw = text.trim();
  const message = status === 403
    ? "This window lost its connection to MAGPIE's engine (it was probably restarted). Close MAGPIE and open it again."
    : status === 413 ? "That was too big to send to MAGPIE's engine."
    : raw && raw.length < 200 && !raw.startsWith("<") ? raw
    : `MAGPIE's engine answered with an error (${status}). Try again.`;
  return { code: "http", message, detail: raw.slice(0, 500), suggest_update: false };
}

export async function api<T>(path: string, body?: unknown, method?: "DELETE"): Promise<T> {
  const init: RequestInit = {
    method: method ?? (body === undefined ? "GET" : "POST"),
    headers: { "X-MAGPIE-Token": TOKEN, ...(body === undefined ? {} : { "Content-Type": "application/json" }) },
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
    cache: "no-store",
  };
  let res: Response;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError(0, { code: "offline", message: "MAGPIE's engine isn't responding. Restart MAGPIE.", detail: "", suggest_update: false });
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON (e.g. a 403 from the security check) */
  }
  if (!res.ok) {
    const err = (data as { error?: ApiErrorBody } | null)?.error;
    throw new ApiError(res.status, err ?? plainError(res.status, text));
  }
  return data as T;
}

/**
 * Server-Sent Events over fetch() (EventSource can't send our token header).
 * Calls onEvent for each "data:" message; reconnects after a drop.
 * Returns a function that stops listening.
 */
export function listenEvents(onEvent: (ev: Record<string, unknown>) => void, onStatus?: (ok: boolean) => void): () => void {
  let stopped = false;
  let controller: AbortController | null = null;

  async function connect(): Promise<void> {
    while (!stopped) {
      controller = new AbortController();
      try {
        const res = await fetch("/api/events", {
          headers: { "X-MAGPIE-Token": TOKEN },
          signal: controller.signal,
          cache: "no-store",
        });
        if (!res.ok || !res.body) throw new Error(String(res.status));
        onStatus?.(true);
        const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
        let buf = "";
        for (;;) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += value;
          let cut: number;
          while ((cut = buf.indexOf("\n\n")) >= 0) {
            const block = buf.slice(0, cut);
            buf = buf.slice(cut + 2);
            const data = block
              .split("\n")
              .filter((l) => l.startsWith("data:"))
              .map((l) => l.slice(5).trimStart())
              .join("\n");
            if (data) {
              try {
                onEvent(JSON.parse(data));
              } catch {
                /* ignore a malformed message */
              }
            }
          }
        }
      } catch {
        /* dropped: retry below */
      }
      if (stopped) return;
      onStatus?.(false);
      await new Promise((r) => setTimeout(r, 1500));
    }
  }

  void connect();
  return () => {
    stopped = true;
    controller?.abort();
  };
}

/** POST raw bytes (e.g. a PNG the window drew from an SVG) with the token header; JSON answer. */
export async function apiBlob<T>(path: string, blob: Blob, type: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", headers: { "X-MAGPIE-Token": TOKEN, "Content-Type": type }, body: blob,
                              credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, { code: "offline", message: "MAGPIE's engine isn't responding. Restart MAGPIE.", detail: "", suggest_update: false });
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    /* not JSON */
  }
  if (!res.ok) {
    const err = (data as { error?: ApiErrorBody } | null)?.error;
    throw new ApiError(res.status, err ?? plainError(res.status, text));
  }
  return data as T;
}

/** POST (empty body) and get raw bytes back (Touch Up's decode of a HEIC/TIFF into PNG). */
export async function apiPostBytes(path: string): Promise<Blob> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", headers: { "X-MAGPIE-Token": TOKEN }, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, { code: "offline", message: "MAGPIE's engine isn't responding. Restart MAGPIE.", detail: "", suggest_update: false });
  }
  if (!res.ok) {
    const text = await res.text();
    let err: ApiErrorBody | undefined;
    try {
      err = (JSON.parse(text) as { error?: ApiErrorBody }).error;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, err ?? plainError(res.status, text));
  }
  return res.blob();
}

/** GET raw bytes with the token header (the Design Ripper's font preview: new FontFace(name, bytes)). */
export async function apiBytes(path: string): Promise<ArrayBuffer> {
  let res: Response;
  try {
    res = await fetch(path, { headers: { "X-MAGPIE-Token": TOKEN }, credentials: "same-origin", cache: "no-store" });
  } catch {
    throw new ApiError(0, { code: "offline", message: "MAGPIE's engine isn't responding. Restart MAGPIE.", detail: "", suggest_update: false });
  }
  if (!res.ok) {
    const text = await res.text();
    let err: ApiErrorBody | undefined;
    try {
      err = (JSON.parse(text) as { error?: ApiErrorBody }).error;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, err ?? plainError(res.status, text));
  }
  return res.arrayBuffer();
}

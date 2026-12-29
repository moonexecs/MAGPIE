// A picture dragged in from a web page (Google Images, Discord, any site): what to fetch, best
// first. Pure, tested by frontend/tests/webdrop.test.ts. Files from Explorer don't come here: they
// carry no link or HTML, and Python gets their paths.

const PICTURE = /\.(png|jpe?g|webp|gif|avif|bmp|svg)$/i;

function web(url: string | null | undefined, base?: string): URL | null {
  try {
    const u = new URL((url ?? "").trim(), base);
    return u.protocol === "https:" || u.protocol === "http:" ? u : null;
  } catch {
    return null;
  }
}

/** The first web link in a dragged text/uri-list. */
export function draggedLink(uriList: string): string | null {
  for (const line of uriList.split(/\r?\n/)) {
    if (line.startsWith("#")) continue;
    const u = web(line);
    if (u) return u.href;
  }
  return null;
}

/**
 * `strong`: links that are the full picture (Google's result link names it; a link ending in .png).
 * `weak`: the picture as the page showed it, often a small copy; used after the dragged bytes.
 */
export function pictureLinks(link: string | null, imgSrc: string | null): { strong: string[]; weak: string[] } {
  const strong: string[] = [], weak: string[] = [];
  const add = (list: string[], u: URL | null) => {
    if (u && !strong.includes(u.href) && !weak.includes(u.href)) list.push(u.href);
  };
  const l = web(link), src = web(imgSrc, link ?? undefined);
  if (l) {
    if (/(^|\.)google\./i.test(l.hostname)) add(strong, web(l.searchParams.get("imgurl")));
    if (PICTURE.test(l.pathname)) add(strong, l);
  }
  if (src && PICTURE.test(src.pathname)) add(strong, src);
  else add(weak, src);
  return { strong: strong.slice(0, 4), weak };
}

/** The bytes of a data:image/...;base64 picture (the page's rules don't allow fetching data: links). */
export function dataPicture(src: string): Blob | null {
  const m = /^data:(image\/[\w.+-]+);base64,(.+)$/is.exec(src.trim());
  if (!m) return null;
  try {
    return new Blob([Uint8Array.from(atob(m[2]), (c) => c.charCodeAt(0))], { type: m[1].toLowerCase() });
  } catch {
    return null;
  }
}

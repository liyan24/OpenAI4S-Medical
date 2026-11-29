import { tableShape } from "../csv/csv";
import { _thumbCache } from "../../stores/artifacts";
import { artifactCacheKey, artUrl } from "./cache";
import { el, fetchArtifactText, icon, looksBinary } from "./api";
import type { ArtifactRow } from "./types";
import { TEXT_EXT } from "./types";

/** Tile previews kept at once; the least recently shown goes first. */
export const THUMB_CACHE_LIMIT = 64;

/**
 * app.js:8428-8432, keyed and bounded. One read per artifact version and
 * preview kind, keeping only what the tile shows.
 *
 * The key was id + size, so a new version of the same length kept the old
 * preview; an error page, or a read that failed, stayed cached for the page's
 * life; and data tiles downloaded and parsed the whole file again on every
 * Files repaint. Entries now live in a bounded LRU, and a failed read is
 * dropped so the next paint retries it.
 */
function thumbRead<T>(kind: string, a: ArtifactRow, derive: (text: string) => T): Promise<T> {
  const cache = _thumbCache.value as Record<string, Promise<unknown>>;
  const key = `${kind}|${artifactCacheKey(a)}|${a.size_bytes ?? ""}`;
  const hit = cache[key] as Promise<T> | undefined;
  if (hit) {
    delete cache[key];
    cache[key] = hit;
    return hit;
  }
  const read = fetchArtifactText(artUrl(a)).then(derive);
  cache[key] = read;
  read.catch(() => {
    if (cache[key] === read) delete cache[key];
  });
  const keys = Object.keys(cache);
  for (const stale of keys.slice(0, Math.max(0, keys.length - THUMB_CACHE_LIMIT))) delete cache[stale];
  return read;
}

/** A text tile: its first 16 lines, at most 900 characters; null when binary. */
function textSnippet(txt: string): string | null {
  if (looksBinary(txt)) return null;
  return txt
    .slice(0, 4096)
    .replace(/\r/g, "")
    .split("\n")
    .slice(0, 16)
    .join("\n")
    .slice(0, 900)
    .replace(/\s+$/, "");
}

/** app.js:8435 */
export function thumbFallback(d: HTMLElement, name?: string): void {
  d.className = "big";
  d.innerHTML = icon(name || "file", 28);
}

function dataCol(iconName: string, label: string): HTMLElement {
  const c = el("div", "col");
  const ic = el("span", "ic");
  ic.innerHTML = icon(iconName, 12);
  c.appendChild(ic);
  c.appendChild(el("span", null, label));
  return c;
}

function fillDataPreview(d: HTMLElement, a: ArtifactRow): void {
  thumbRead("data", a, (txt) => tableShape(txt, a))
    .then((shape) => {
      d.innerHTML = "";
      if (!shape) {
        d.appendChild(dataCol("table", "data"));
        return;
      }
      const { rows, columns: cols } = shape;
      d.appendChild(
        el(
          "div",
          "rc",
          rows +
            (rows === 1 ? " row · " : " rows · ") +
            cols.length +
            (cols.length === 1 ? " column" : " columns"),
        ),
      );
      cols.slice(0, 3).forEach((cn) => d.appendChild(dataCol("type", cn)));
    })
    .catch(() => {
      d.innerHTML = "";
      d.appendChild(dataCol("table", "data"));
    });
}

function fillTextPreview(d: HTMLElement, a: ArtifactRow): void {
  thumbRead("text", a, textSnippet)
    .then((snip) => {
      if (snip === null) return thumbFallback(d, "file");
      if (!snip.trim()) return thumbFallback(d, "file-text");
      d.textContent = snip;
    })
    .catch(() => thumbFallback(d, "file-text"));
}

/** app.js:8416-8424 */
export function tileThumb(a: ArtifactRow): HTMLElement {
  const t = el("div", "thumb");
  const ct = a.content_type || "";
  const nm = (a.filename || "").toLowerCase();
  if (ct.startsWith("image/") || /\.(png|jpe?g|gif|webp|svg)$/i.test(nm)) {
    const im = el("img");
    im.src = artUrl(a);
    t.appendChild(im);
  } else if (/csv|tsv/.test(ct) || /\.(csv|tsv)$/i.test(nm)) {
    const d = el("div", "data");
    d.appendChild(el("div", "rc", "…"));
    t.appendChild(d);
    fillDataPreview(d, a);
  } else if (/\bjson\b/.test(ct) || /\.json$/i.test(nm)) {
    const d = el("div", "data");
    d.appendChild(el("div", "rc", "…"));
    t.appendChild(d);
    fillDataPreview(d, a);
  } else if (TEXT_EXT.test(nm) || ct.startsWith("text/")) {
    const d = el("div", "txt");
    t.appendChild(d);
    fillTextPreview(d, a);
  } else {
    const b = el("span", "big");
    b.innerHTML = icon("file", 28);
    t.appendChild(b);
  }
  return t;
}

export function tileThumbBig(a: ArtifactRow): HTMLElement {
  const t = tileThumb(a);
  t.className = "a-thumb";
  return t;
}

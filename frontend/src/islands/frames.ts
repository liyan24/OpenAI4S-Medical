/**
 * Artifact iframe sandbox helpers. Artifact HTML starts inert. Only a scoped
 * grant on the alternate loopback origin can enable scripts; PDF stays inert.
 */

/** Empty sandbox: no scripts, no forms, no same-origin, no popups. */
export const ARTIFACT_IFRAME_SANDBOX = "";
export const INTERACTIVE_ARTIFACT_SANDBOX = "allow-scripts allow-same-origin";

export type ArtifactIframeKind = "pdf" | "html-preview";

export type SandboxTarget = {
  setAttribute: (name: string, value: string) => void;
  getAttribute?: (name: string) => string | null;
  removeAttribute?: (name: string) => void;
};

/** PDF and the initial HTML preview share the empty sandbox token. */
export function applyArtifactIframeSandbox(
  frame: SandboxTarget,
  _kind: ArtifactIframeKind,
): void {
  frame.setAttribute("sandbox", ARTIFACT_IFRAME_SANDBOX);
}

/** The inert app-origin preview of an artifact id or a version id. */
export function htmlPreviewSrc(ident: string): string {
  return `/preview/${encodeURIComponent(ident)}`;
}

type PreviewLocation = Pick<Location, "hostname" | "protocol" | "port">;

/**
 * Only the daemon's other loopback name at this HTTP port is verified. There
 * is no override: the server never injects one, and the grant response is
 * compared against this value before the frame navigates anywhere.
 */
export function resolveSandboxOrigin(loc: PreviewLocation | null | undefined): string {
  if (!loc || loc.protocol !== "http:") return "";
  const other = loc.hostname === "127.0.0.1" ? "http://localhost" :
    loc.hostname === "localhost" ? "http://127.0.0.1" : "";
  if (!other) return "";
  const url = new URL(other);
  url.port = loc.port;
  return url.origin;
}

/** Accept only the granted document, never a protocol-relative or API URL. */
export function grantedHtmlPreviewSrc(
  origin: string,
  grant: unknown,
  artifactId: string,
): string {
  if (!origin || !grant || typeof grant !== "object") return "";
  const { path, origin: grantedOrigin } = grant as Record<string, unknown>;
  if (grantedOrigin !== origin || typeof path !== "string") return "";
  const match = /^\/sandbox\/([A-Za-z0-9_.-]+)\/preview\/([^/?#]+)$/.exec(path);
  if (!match || match[2] !== encodeURIComponent(artifactId)) return "";
  return origin + path;
}

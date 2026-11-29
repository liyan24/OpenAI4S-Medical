import { defaultModelName } from "../../stores/customize";
import { _openGen, currentId, project } from "../../stores/session";
import { hostFn, isReady } from "../chrome/host";
import { sub } from "../ws/connect";
import { api } from "./api";
import { $ } from "./dom";

export type SessionCreation = Promise<string> & { opened: Promise<void> };

export function createSession(projectId: string | null): SessionCreation {
  const navigationGen = _openGen.value || 0;
  const frameReady = (async (): Promise<string> => {
    const frame = (await api("/frames", {
      method: "POST",
      body: JSON.stringify({
        project_id: projectId || undefined,
        model: defaultModelName.value,
      }),
    })) as { id?: string } | null;
    const frameId = frame?.id || "";
    if (!frameId) throw new Error("session creation returned no id");
    return frameId;
  })() as SessionCreation;
  frameReady.opened = frameReady
    .then(async (frameId) => {
      const workspace = $("#workspace");
      const workspaceVisible = !!workspace && !workspace.classList.contains("hidden");
      if (
        !currentId.value &&
        (project.value || null) === (projectId || null) &&
        (_openGen.value || 0) === navigationGen &&
        workspaceVisible
      ) {
        await adoptCreatedFrame(frameId, projectId);
      }
    })
    .catch(() => {});
  void frameReady.catch(() => {});
  return frameReady;
}

export async function adoptCreatedFrame(
  frameId: string,
  projectId: string | null,
  fns: {
    loadSessions?: (() => Promise<unknown> | unknown) | null;
    openConversation?: ((fid: string, pid?: string | null) => Promise<unknown> | unknown) | null;
  } = {},
): Promise<void> {
  const navigationGen = _openGen.value;
  currentId.value = frameId;
  sub(frameId);
  const loadSessions = fns.loadSessions ?? hostFn("loadSessions");
  if (isReady(loadSessions)) await loadSessions();
  if (
    _openGen.value === navigationGen &&
    currentId.value === frameId &&
    (project.value || null) === (projectId || null)
  ) {
    const openConversation = fns.openConversation ?? hostFn("openConversation");
    if (isReady(openConversation)) await openConversation(frameId, projectId);
  }
}

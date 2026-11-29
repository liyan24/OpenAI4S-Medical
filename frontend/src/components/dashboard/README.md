# frontend/src/components/dashboard

[中文说明](README_zh.md)

F-13 workbench chrome. Frozen ids match `tests/webui-contract.md` (`#dashboard`, `#dash-projects`, `#dash-sessions`, `#workspace`, `#messages`, `#dock-notebook`). `#composer-hint` is `role=status aria-live=polite`. `#tab-close` is a real button. The disconnect banner replaces the missing `#conn-dot`.

## Files

| File | Responsibility |
| --- | --- |
| [`DashHero.tsx`](DashHero.tsx) | `DashHeroText`: the dashboard headline and one-line pitch from `copy.ts`, repainted on a language switch through `onLanguageChange`. |
| [`ModelSelect.tsx`](ModelSelect.tsx) | Composer `#model-select`, rendered from the Customize model stores. With a session open it shows that session's own pinned model (`composerSelection`), with a disabled placeholder when the pin names a profile the list no longer offers; otherwise the server default. A change calls `chooseComposerModel`. |
| [`ModelSelect.test.tsx`](ModelSelect.test.tsx) | One option per `/models` entry with the default selected, an empty option before any load, change → `PUT /models/default`, a refused change restores the previous choice. With a session open: the session's pin is shown instead of the default (unpinned or another session's pin → default; an unlisted pin or an earlier revision → disabled placeholder, and choosing the entry re-pins to its current revision); a change re-pins the session (`POST /frames/{id}/model-binding {model_id}`) before `PUT /models/default`, then reloads the list; a refused re-pin changes neither and re-reads the pin; a stale choice reloads the list; a refused default (team `admin_only`) keeps the session's switch; two quick choices go out in order and only the latest finishes; refusals for a superseded choice or a session the user has left change nothing; neither a late answer nor a slow pin read undoes the switch; a send's 202 pair is taken unless a model was chosen after the send started; a pin the list cannot place reloads it once; an older choice's refused default does not undo a newer one; the running-turn hint. With no session open, a member is told the default is an admin's. |
| [`Shell.tsx`](Shell.tsx) | Dashboard + workspace + composer + project modal markup. The right dock mounts the routing `GraphPanel` as its Task network pane. The dashboard hero holds the headline and primary actions. Deep-link first paint and uncontrolled `#conv-title` behavior remain unchanged. |
| [`Shell.test.tsx`](Shell.test.tsx) | The first paint before routing: a session or project deep link hides `#dashboard` and shows `#route-loading`; the root shows the dashboard with the indicator hidden. New project is the hero's primary (`solid-btn`) action, and it and Import live in the hero, not the header. A repaint leaves the session title alone. |
| [`copy.ts`](copy.ts) | `dashT`: the hero copy (zh/en), kept out of the generated `i18n/en.ts` / `zh.ts` extract. |
| [`dashboard.css`](dashboard.css) | `#conn-banner`, menu focus, `#route-loading` (a sibling rule retires it once either view is shown), the hero layout, and the project modal. Global tokens stay with F-21. |
| [`index.ts`](index.ts) | `Shell` plus keyboard-activate helpers for later tile/tab lanes. |

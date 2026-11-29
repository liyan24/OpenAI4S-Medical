# frontend/src/components

[中文说明](README_zh.md)

View components owned by F-series lanes. Each area is a subdirectory (`customize/`, `dashboard/`, …). Lanes import `stores/` and do not edit them.
Preact view containers. Each F-series lane owns `components/<area>/` and does not edit another lane's files.
Lane-owned Preact views. Each F-series item adds `components/<area>/` and does not edit another lane's files.

## Subdirectories

| Directory | Responsibility |
| --- | --- |
| [`artifacts/`](artifacts/) | F-17 Files dock (M-03 search / filter / pagination / deep link). |
| [`customize/`](customize/) | F-19 Customize modal: nine tabs plus routing model/specialist catalogs. |
| [`dashboard/`](dashboard/) | F-13 dashboard / workspace chrome (frozen ids, `#composer-hint`, disconnect banner). |
| [`routing/`](routing/) | SVG task-network dock panel with sample runs and example graphs. |
| [`attention/`](attention/) | M-02 Dashboard attention cards (`#dash-attention`). |
| [`onboarding/`](onboarding/) | M-01 first-run wizard overlay and tri-state capability badges. |

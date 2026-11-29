import { useState } from "preact/hooks";
import { t } from "../../i18n";
import { apiErrorText } from "../../features/customize/api";
import {
  saveRoutingModelDescription,
  type RoutingModel,
  type RoutingSpecialist,
} from "../../features/routing";
import { Empty, Pill, Subhead } from "./ui";

export function ModelCatalog({
  models,
  onModelSaved,
}: {
  models: RoutingModel[];
  onModelSaved: (id: string, description: string) => void;
}) {
  return (
    <section aria-labelledby="routing-models-heading">
      <Subhead>
        <span id="routing-models-heading">{t("routing.catalog.models")}</span>
      </Subhead>
      <div class="cust-sub">{t("routing.catalog.modelsDesc")}</div>
      {models.length ? (
        models.map((model) => (
          <ModelDescriptionRow key={model.id} model={model} onSaved={onModelSaved} />
        ))
      ) : (
        <Empty>{t("routing.catalog.emptyModels")}</Empty>
      )}
    </section>
  );
}

export function ModelDescriptionRow({
  model,
  onSaved,
}: {
  model: RoutingModel;
  onSaved: (id: string, description: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(model.description);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const save = async () => {
    if (saving) return;
    setSaving(true);
    setError("");
    try {
      await saveRoutingModelDescription(model.id, draft.trim());
      onSaved(model.id, draft.trim());
      setEditing(false);
    } catch (cause) {
      setError(t("routing.catalog.saveFailed", apiErrorText(cause)));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div class="cust-row routing-model-row" data-model-id={model.id}>
      <div class="info">
        <div class="nm">
          <span>{model.id}</span> <Pill>{model.provider}</Pill>
        </div>
        {editing ? (
          <label class="routing-description-editor">
            <span class="skill-lbl">{t("routing.catalog.description")}</span>
            <textarea
              class="cust-input"
              rows={3}
              value={draft}
              aria-label={t("routing.catalog.descriptionFor", model.id)}
              onInput={(event) => setDraft((event.target as HTMLTextAreaElement).value)}
            />
          </label>
        ) : (
          <div class="ds routing-model-description">
            {model.description || t("routing.catalog.noDescription")}
          </div>
        )}
        {model.strengths.length ? (
          <div class="ds">
            {t("routing.catalog.strengths")}: {model.strengths.join(" · ")}
          </div>
        ) : null}
        {error ? <div class="timeline-error" role="alert">{error}</div> : null}
      </div>
      <div class="form-actions">
        {editing ? (
          <>
            <button type="button" class="outline-btn small" disabled={saving} onClick={() => {
              setDraft(model.description);
              setError("");
              setEditing(false);
            }}>
              {t("common.cancel")}
            </button>
            <button type="button" class="solid-btn small" disabled={saving} onClick={() => void save()}>
              {saving ? t("common.saving") : t("common.save")}
            </button>
          </>
        ) : (
          <button type="button" class="outline-btn small" onClick={() => {
            setDraft(model.description);
            setError("");
            setEditing(true);
          }}>
            {t("common.edit")}
          </button>
        )}
      </div>
    </div>
  );
}

export function SpecialistCatalog({ specialists }: { specialists: RoutingSpecialist[] }) {
  return (
    <section aria-labelledby="routing-specialists-heading">
      <Subhead>
        <span id="routing-specialists-heading">{t("routing.catalog.specialists")}</span>
      </Subhead>
      <div class="cust-sub">{t("routing.catalog.specialistsDesc")}</div>
      {specialists.length ? (
        specialists.map((specialist) => (
          <div class="cust-row routing-specialist-row" data-specialist-id={specialist.id} key={specialist.id}>
            <div class="info">
              <div class="nm">
                <span>{specialist.id}</span> <Pill>{specialist.model_id}</Pill>
              </div>
              <div class="ds">{specialist.description}</div>
              <div class="ds">
                {t("routing.catalog.skills")}: {specialist.skill_names.join(" · ") || "—"}
              </div>
              <div class="ds">
                {t("routing.catalog.capabilities")}: {specialist.capabilities.join(" · ") || "—"}
              </div>
            </div>
          </div>
        ))
      ) : (
        <Empty>{t("routing.catalog.emptySpecialists")}</Empty>
      )}
    </section>
  );
}

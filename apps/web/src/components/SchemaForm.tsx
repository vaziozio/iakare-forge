import { useState } from "react";
import { looksLikeSecret } from "../ir/graph";
import type { JsonSchema } from "../ir/types";

interface Props {
  schema: JsonSchema;
  value: Record<string, unknown>;
  onChange: (key: string, value: unknown) => void;
  errors: Record<string, string[]>;
  readiness: string[];
  /** Empty keys that will run with a documented default (key -> value). */
  fallbacks?: Record<string, string>;
}

function types(s: JsonSchema): string[] {
  return Array.isArray(s.type) ? s.type : s.type ? [s.type] : [];
}

export function SchemaForm({ schema, value, onChange, errors, readiness, fallbacks = {} }: Props) {
  const props = Object.entries(schema.properties ?? {});
  if (!props.length) return <p className="muted">No configuration.</p>;
  const required = new Set(schema.required ?? []);
  return (
    <div className="form">
      {props.map(([key, s]) => (
        <Field
          key={key}
          name={key}
          schema={s}
          value={value[key]}
          required={required.has(key) || (readiness.includes(key) && !(key in fallbacks))}
          fallback={fallbacks[key]}
          errors={errors[key] ?? []}
          onChange={(v) => onChange(key, v)}
        />
      ))}
    </div>
  );
}

function Field({
  name,
  schema,
  value,
  required,
  fallback,
  errors,
  onChange,
}: {
  name: string;
  schema: JsonSchema;
  value: unknown;
  required: boolean;
  fallback?: string;
  errors: string[];
  onChange: (v: unknown) => void;
}) {
  const t = types(schema);
  const nullable = t.includes("null");
  const id = `field-${name}`;
  const [secretWarning, setSecretWarning] = useState(false);
  let control: React.ReactNode;

  if (schema.enum) {
    control = (
      <select
        id={id}
        value={value === undefined || value === null ? "" : String(value)}
        onChange={(e) => onChange(e.target.value === "" ? undefined : e.target.value)}
      >
        <option value="">—</option>
        {schema.enum.map((opt) => (
          <option key={String(opt)} value={String(opt)}>
            {String(opt)}
          </option>
        ))}
      </select>
    );
  } else if (t.includes("boolean")) {
    control = <input id={id} type="checkbox" checked={value === true} onChange={(e) => onChange(e.target.checked)} />;
  } else if (t.includes("integer") || t.includes("number")) {
    control = (
      <input
        id={id}
        type="number"
        step={t.includes("integer") ? 1 : "any"}
        min={schema.minimum}
        max={schema.maximum}
        value={typeof value === "number" ? value : ""}
        placeholder={schema.default !== undefined ? `default ${String(schema.default)}` : nullable ? "unset" : ""}
        onChange={(e) => {
          if (e.target.value === "") return onChange(nullable ? null : undefined);
          const n = Number(e.target.value);
          onChange(t.includes("integer") ? Math.trunc(n) : n);
        }}
      />
    );
  } else if (t.includes("array") && schema.items?.enum) {
    const current = Array.isArray(value) ? (value as unknown[]) : [];
    control = (
      <div className="multi" id={id}>
        {schema.items.enum.map((opt) => (
          <label key={String(opt)}>
            <input
              type="checkbox"
              checked={current.includes(opt)}
              onChange={(e) => onChange(e.target.checked ? [...current, opt] : current.filter((x) => x !== opt))}
            />
            {String(opt)}
          </label>
        ))}
      </div>
    );
  } else if (t.includes("array")) {
    const current = Array.isArray(value) ? (value as unknown[]).join(", ") : "";
    control = (
      <input
        id={id}
        value={current}
        placeholder="comma-separated"
        onChange={(e) =>
          onChange(
            e.target.value
              .split(",")
              .map((x) => x.trim())
              .filter(Boolean),
          )
        }
      />
    );
  } else if (t.includes("string") || !t.length) {
    control = (
      <input
        id={id}
        value={typeof value === "string" ? value : ""}
        placeholder={fallback ? `default: ${fallback}` : nullable ? "unset" : ""}
        autoComplete="off"
        onChange={(e) => {
          const v = e.target.value;
          if (looksLikeSecret(name, v)) {
            // Never keep a secret value in the document: secrets are configured as secret:// references.
            setSecretWarning(true);
            return;
          }
          setSecretWarning(false);
          onChange(v === "" ? (nullable ? null : undefined) : v);
        }}
      />
    );
  } else {
    control = <code>{JSON.stringify(value)}</code>;
  }

  return (
    <div className={`field ${errors.length ? "has-error" : ""}`}>
      <label htmlFor={id}>
        {name}
        {required && <b className="req">*</b>}
      </label>
      {control}
      {fallback && (
        <small className="warn-line" role="status">
          Not set: the default <code>{fallback}</code> will be used. {name === "modelId" ? "Pick a model" : "Set a value"} to pin it.
        </small>
      )}
      {schema.description && <small className="muted">{schema.description}</small>}
      {secretWarning && <small className="error">That looks like a secret. Use a credential reference (secret://…) instead.</small>}
      {errors.map((e) => (
        <small key={e} className="error">
          {e}
        </small>
      ))}
    </div>
  );
}

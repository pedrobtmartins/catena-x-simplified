// The composer for a new block notification: ask the customer that received parts of ours to
// block them. Opened with #/blocks/new?parts=… from a part. The customer comes from our data
// (who received the parts), never typed in. What our data has for each part (customer part ID,
// production date, local identifiers) is shown read-only and marked "from our data"; everything
// else the user fills in, once for all parts, with exceptions per part. The backend composes the
// block information from exactly these two sources and lists every problem if something is
// missing.
import { useEffect, useMemo, useState } from "react";
import {
  api,
  ApiError,
  type BlockField,
  type BlockPlan,
  type BlockQuantity,
  type BlockValues,
  type Health,
  type PartListItem,
  shortId,
} from "./api";
import { ErrorAlert } from "./ui";

/** Link to the composer with parts of ours chosen. */
export function blockComposeHref(parts: string[]): string {
  return `#/blocks/new?${new URLSearchParams({ parts: parts.join(",") })}`;
}

type Draft = Record<string, string | { quantityValue: string; itemUnit: string }>;

/** The values given in the form, in the API's form (empty ones left out). */
function given(draft: Draft, fields: BlockField[]): BlockValues {
  const values: BlockValues = {};
  for (const field of fields) {
    const value = draft[field.name];
    if (value === undefined) continue;
    if (typeof value === "string") {
      if (value.trim()) values[field.name] = value.trim();
    } else if (value.quantityValue.trim() !== "") {
      // Only with a number: an empty one is not given (Number("") would make up a 0). A number
      // without a unit goes on, and the backend says the unit is missing.
      values[field.name] = { quantityValue: Number(value.quantityValue), itemUnit: value.itemUnit } as BlockQuantity;
    }
  }
  return values;
}

function isGiven(draft: Draft | undefined, name: string): boolean {
  const value = draft?.[name];
  if (value === undefined) return false;
  return typeof value === "string" ? value.trim() !== "" : value.quantityValue.trim() !== "" && value.itemUnit !== "";
}

function FieldInput({
  field,
  value,
  units,
  idPrefix,
  onChange,
}: {
  field: BlockField;
  value: Draft[string] | undefined;
  units: string[];
  idPrefix: string;
  onChange: (value: Draft[string]) => void;
}) {
  const id = `${idPrefix}-${field.name}`;
  if (field.kind === "quantity") {
    const q = typeof value === "object" ? value : { quantityValue: "", itemUnit: "" };
    return (
      <div className="quantity">
        <input
          id={id}
          className="input"
          type="number"
          min={0}
          step="any"
          inputMode="decimal"
          value={q.quantityValue}
          onChange={(e) => onChange({ ...q, quantityValue: e.target.value })}
          aria-label={`${field.label}: quantity`}
        />
        <select
          className="input"
          value={q.itemUnit}
          onChange={(e) => onChange({ ...q, itemUnit: e.target.value })}
          aria-label={`${field.label}: unit`}
        >
          <option value="">unit…</option>
          {units.map((u) => (
            <option key={u} value={u}>
              {u.replace(/^unit:/, "")}
            </option>
          ))}
        </select>
      </div>
    );
  }
  return (
    <input
      id={id}
      className={`input${field.kind === "bpna" ? " mono" : ""}`}
      type={field.kind === "timestamp" ? "date" : "text"}
      value={typeof value === "string" ? value : ""}
      placeholder={field.kind === "bpna" ? "BPNA…" : undefined}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

function FromDataValue({ name, value }: { name: string; value: unknown }) {
  if (name === "localIdentifiers" && Array.isArray(value)) {
    return (
      <span className="cell-mono wrap-ids">
        {value.map((i: { key: string; value: string }) => `${i.key.replace(/^customKey:/, "")}: ${i.value}`).join(", ") ||
          "—"}
      </span>
    );
  }
  const text = String(value);
  return <span className="cell-mono">{/T00:00:00$/.test(text) ? text.slice(0, 10) : text}</span>;
}

function AddPart({ onAdd, chosen }: { onAdd: (gid: string) => void; chosen: string[] }) {
  const [search, setSearch] = useState("");
  const [results, setResults] = useState<PartListItem[]>([]);
  useEffect(() => {
    if (search.trim().length < 2) {
      setResults([]);
      return;
    }
    const timer = setTimeout(
      () => api.parts({ search: search.trim(), limit: 8, offset: 0 }).then((p) => setResults(p.items), () => setResults([])),
      250,
    );
    return () => clearTimeout(timer);
  }, [search]);
  return (
    <div className="field wide add-part">
      <label htmlFor="add-part">Add another part of yours</label>
      <input
        id="add-part"
        className="input"
        value={search}
        placeholder="Search by Catena-X ID, part number or name"
        onChange={(e) => setSearch(e.target.value)}
      />
      {results.length > 0 && (
        <ul className="item-list">
          {results
            .filter((p) => !chosen.includes(p.global_asset_id))
            .map((p) => (
              <li key={p.global_asset_id}>
                <div className="part-link">
                  <strong>{p.serial ?? p.name_at_manufacturer ?? "Part"}</strong>
                  <span className="cell-id">{p.global_asset_id}</span>
                </div>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    onAdd(p.global_asset_id);
                    setSearch("");
                  }}
                >
                  Add
                </button>
              </li>
            ))}
        </ul>
      )}
    </div>
  );
}

export function BlockCompose({ query, health }: { query: string; health: Health | null }) {
  const initial = useMemo(
    () => (new URLSearchParams(query).get("parts") ?? "").split(",").filter(Boolean),
    [query],
  );
  const [parts, setParts] = useState<string[]>(initial);
  const [customer, setCustomer] = useState<string | null>(null);
  const [plan, setPlan] = useState<BlockPlan | null>(null);
  const [problemId, setProblemId] = useState("");
  const [description, setDescription] = useState("");
  const [responseBy, setResponseBy] = useState("");
  const [values, setValues] = useState<Draft>({});
  const [exceptions, setExceptions] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [problems, setProblems] = useState<string[]>([]);

  useEffect(() => {
    if (parts.length === 0) {
      setPlan(null);
      return;
    }
    api.blockPlan(parts, customer).then(setPlan, (e: Error) => setError(e.message));
  }, [parts, customer]);

  const planned = plan?.parts ?? [];
  const fields = plan?.fields ?? [];
  const dataFields = fields.filter((f) => f.from_data);
  // What the user fills in: every field our data never has, and those it lacks for some part.
  const missingFromData = new Set(planned.flatMap((p) => p.needs));
  const userFields = fields.filter((f) => !f.from_data || missingFromData.has(f.name));
  const chosenCustomer = plan?.customer ?? null;
  const suggestions = plan?.customers.find((c) => c.bpnl === chosenCustomer)?.suggestions ?? [];
  const today = new Date().toISOString().slice(0, 10);

  // Required values still missing, per field: given for all parts, or for each part lacking it.
  const stillMissing = userFields
    .filter((f) => f.required)
    .filter((f) => !isGiven(values, f.name))
    .map((f) => ({
      field: f,
      parts: planned.filter((p) => (f.from_data ? p.needs.includes(f.name) : true) && !isGiven(exceptions[p.global_asset_id], f.name)),
    }))
    .filter((m) => m.parts.length > 0);
  const responseInPast = responseBy !== "" && responseBy < today;
  const ready =
    Boolean(chosenCustomer) &&
    (plan?.problems.length ?? 1) === 0 &&
    problemId.trim() !== "" &&
    description.trim() !== "" &&
    stillMissing.length === 0 &&
    !responseInPast;

  const submit = async (send: boolean) => {
    setBusy(true);
    setError(null);
    setProblems([]);
    try {
      const perPart: Record<string, BlockValues> = {};
      for (const [gid, draft] of Object.entries(exceptions)) {
        const v = given(draft, userFields);
        if (Object.keys(v).length > 0) perPart[gid] = v;
      }
      const created = await api.createBlock({
        parts,
        customer: chosenCustomer,
        problem_id: problemId.trim(),
        problem_description: description.trim(),
        expected_response_by: responseBy ? new Date(`${responseBy}T23:59:59`).toISOString() : null,
        values: given(values, userFields),
        exceptions: perPart,
        send,
      });
      window.location.hash = `#/blocks/${created.id}`;
    } catch (e) {
      if (e instanceof ApiError && e.problems.length > 0) {
        setError(e.message);
        setProblems(e.problems);
      } else setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <nav className="breadcrumb" aria-label="Breadcrumb">
        <a href="#/notifications?box=outbound">Notifications</a>
        <span aria-hidden="true">/</span>
        <span>New block notification</span>
      </nav>

      <div className="page-head">
        <h1>New block notification</h1>
        <p>
          Ask the customer that received parts of yours to block or sort them out. The customer comes from your data;
          each part's block information is made of what your data has and what you fill in here, nothing else.
        </p>
        <div className="legend source-legend">
          <span>
            <span className="source-tag from-data">From your data</span> read from your twins, not editable here
          </span>
          <span>
            <span className="source-tag from-user">You fill in</span> required unless marked optional
          </span>
        </div>
      </div>

      <div className="two-col">
        <div className="main-col">
          <section className="card" aria-labelledby="parts-title">
            <h2 id="parts-title">
              Parts <span className="muted">({parts.length})</span>
            </h2>
            <ul className="item-list">
              {parts.map((gid) => {
                const p = planned.find((x) => x.global_asset_id === gid);
                return (
                  <li key={gid}>
                    <div className="part-link">
                      <strong>{p?.label.replace(/ \(urn:uuid:.*\)$/, "") ?? "Part"}</strong>
                      <span className="cell-id">{gid}</span>
                      {p?.problem && <span className="error-text sub">{p.problem}</span>}
                    </div>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setParts(parts.filter((x) => x !== gid))}
                      aria-label={`Remove ${gid}`}
                    >
                      Remove
                    </button>
                  </li>
                );
              })}
              {parts.length === 0 && <li className="muted">No parts chosen. Start from a part, or add one below.</li>}
            </ul>
            <AddPart chosen={parts} onAdd={(gid) => setParts([...parts, gid])} />
          </section>

          <section className="card" aria-labelledby="data-title">
            <div className="card-head">
              <h2 id="data-title">
                <span className="source-tag from-data">From your data</span> Block information of each part
              </h2>
              <span className="sub">Sent as your twins have it. Dates without a time are sent as that day.</span>
            </div>
            <div className="table-box block-table">
              <table className="fit">
                <thead>
                  <tr>
                    <th scope="col">Part</th>
                    {dataFields.map((f) => (
                      <th scope="col" key={f.name}>
                        {f.label}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {planned
                    .filter((p) => !p.problem)
                    .map((p) => (
                      <tr key={p.global_asset_id}>
                        <td>
                          <div className="part-link">
                            <strong>{p.label.replace(/ \(urn:uuid:.*\)$/, "")}</strong>
                            <span className="cell-id" title={p.global_asset_id}>
                              {shortId(p.global_asset_id)}
                            </span>
                            <span className="sub wrap-ids">
                              Local identifiers: <FromDataValue name="localIdentifiers" value={p.from_data.localIdentifiers ?? []} />
                            </span>
                          </div>
                        </td>
                        {dataFields.map((f) => (
                          <td key={f.name}>
                            {p.from_data[f.name] !== undefined ? (
                              <FromDataValue name={f.name} value={p.from_data[f.name]} />
                            ) : (
                              <span className="badge badge-warn">Not in your data: fill in below</span>
                            )}
                          </td>
                        ))}
                      </tr>
                    ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card form" aria-labelledby="problem-title">
            <h2 id="problem-title">
              <span className="source-tag from-user">You fill in</span> Problem
            </h2>
            <div className="field wide">
              <label htmlFor="problem-id">Problem ID: the customer's reference of the problem</label>
              <input
                id="problem-id"
                className="input mono"
                value={problemId}
                maxLength={255}
                onChange={(e) => setProblemId(e.target.value)}
                placeholder="As agreed with the customer"
              />
              {suggestions.length > 0 ? (
                <div className="suggestions" role="group" aria-label="Problem ID suggestions">
                  <span className="sub">Investigations {chosenCustomer} sent you:</span>
                  {suggestions.map((s) => (
                    <button
                      key={s.problem_id}
                      type="button"
                      className="btn btn-secondary btn-sm suggestion"
                      aria-pressed={problemId === s.problem_id}
                      title={`Use ${s.problem_id}`}
                      onClick={() => setProblemId(s.problem_id)}
                    >
                      <span className="mono">{s.problem_id.slice(0, 8)}…</span>
                      <span>{s.description ?? "No description"}</span>
                      {s.concerns.length > 0 && <span className="badge badge-own">about these parts</span>}
                    </button>
                  ))}
                </div>
              ) : (
                <span className="sub">
                  No investigation from this customer to suggest: enter the reference agreed with them.
                </span>
              )}
            </div>
            <div className="field wide">
              <label htmlFor="problem-description">Problem description: why the parts must be blocked</label>
              <textarea
                id="problem-description"
                className="textarea"
                rows={4}
                maxLength={1000}
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                placeholder="What is wrong with the parts, which period or lot"
              />
              <span className="sub">{description.length}/1000</span>
            </div>
            <div className="field">
              <label htmlFor="response-by">Response expected by (optional)</label>
              <input
                id="response-by"
                className="input"
                type="date"
                min={today}
                value={responseBy}
                onChange={(e) => setResponseBy(e.target.value)}
              />
              {responseInPast && <span className="error-text sub">This date is in the past.</span>}
            </div>
          </section>

          <section className="card form" aria-labelledby="values-title">
            <div className="card-head">
              <h2 id="values-title">
                <span className="source-tag from-user">You fill in</span> Block information for all parts
              </h2>
              <span className="sub">Your data does not have these: entered once, used for every part.</span>
            </div>
            <div className="form-grid">
              {userFields.map((f) => (
                <div className="field" key={f.name}>
                  <label htmlFor={`all-${f.name}`}>
                    {f.label}
                    {!f.required && <span className="muted"> (optional)</span>}
                    {f.from_data && <span className="muted"> (missing in your data for some parts)</span>}
                  </label>
                  <FieldInput
                    field={f}
                    value={values[f.name]}
                    units={plan?.item_units ?? []}
                    idPrefix="all"
                    onChange={(v) => setValues({ ...values, [f.name]: v })}
                  />
                </div>
              ))}
            </div>
          </section>

          {planned.filter((p) => !p.problem).length > 1 && (
            <section className="card" aria-labelledby="exceptions-title">
              <div className="card-head">
                <h2 id="exceptions-title">
                  <span className="source-tag from-user">You fill in</span> Exceptions per part (optional)
                </h2>
                <span className="sub">A value here replaces the one for all parts, for that part only.</span>
              </div>
              {planned
                .filter((p) => !p.problem)
                .map((p) => {
                  const fieldsHere = userFields.filter((f) => !f.from_data || p.needs.includes(f.name));
                  const count = Object.keys(given(exceptions[p.global_asset_id] ?? {}, fieldsHere)).length;
                  return (
                    <details key={p.global_asset_id} className="exception">
                      <summary>
                        <strong>{p.label.replace(/ \(urn:uuid:.*\)$/, "")}</strong>{" "}
                        <span className="cell-id" title={p.global_asset_id}>
                          {shortId(p.global_asset_id)}
                        </span>
                        {count > 0 && (
                          <span className="badge badge-outline">
                            {count} {count === 1 ? "exception" : "exceptions"}
                          </span>
                        )}
                      </summary>
                      <div className="form-grid">
                        {fieldsHere.map((f) => (
                          <div className="field" key={f.name}>
                            <label htmlFor={`${p.global_asset_id}-${f.name}`}>{f.label}</label>
                            <FieldInput
                              field={f}
                              value={exceptions[p.global_asset_id]?.[f.name]}
                              units={plan?.item_units ?? []}
                              idPrefix={p.global_asset_id}
                              onChange={(v) =>
                                setExceptions({
                                  ...exceptions,
                                  [p.global_asset_id]: { ...(exceptions[p.global_asset_id] ?? {}), [f.name]: v },
                                })
                              }
                            />
                          </div>
                        ))}
                      </div>
                    </details>
                  );
                })}
            </section>
          )}
        </div>

        <aside className="card" aria-labelledby="customer-title">
          <h2 id="customer-title">
            <span className="source-tag from-data">From your data</span> Customer
          </h2>
          {plan && plan.customers.length > 1 ? (
            <>
              <p className="sub card-gap">These parts went to several customers; a block notification goes to one:</p>
              <ul className="recipient-list">
                {plan.customers.map((c) => (
                  <li key={c.bpnl}>
                    <label className="check">
                      <input
                        type="radio"
                        name="customer"
                        checked={chosenCustomer === c.bpnl}
                        onChange={() => setCustomer(c.bpnl)}
                      />
                      <span className="cell-mono">{c.bpnl}</span>
                    </label>
                    <span className="sub">
                      {c.name ? `${c.name} · ` : ""}
                      {c.parts.length} {c.parts.length === 1 ? "part" : "parts"}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : plan?.customers.length === 1 ? (
            <ul className="recipient-list">
              <li>
                <span className="cell-mono">{plan.customers[0].bpnl}</span>
                <span className="sub">{plan.customers[0].name ?? "received these parts"}</span>
              </li>
            </ul>
          ) : (
            <p className="muted card-gap">{parts.length === 0 ? "Choose at least one part." : "No customer known for these parts."}</p>
          )}

          {plan && plan.problems.length > 0 && (
            <div className="alert alert-error" role="alert">
              <ul className="problem-list">
                {plan.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            </div>
          )}
          {stillMissing.length > 0 && plan && plan.problems.length === 0 && (
            <div className="still-missing">
              <span className="overline">Still to fill in</span>
              <ul>
                {stillMissing.map(({ field, parts: lacking }) => (
                  <li key={field.name}>
                    {field.label}
                    {lacking.length < planned.length && (
                      <span className="sub">
                        {" "}
                        for {lacking.length} of {planned.length} parts
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {problems.length > 0 ? (
            <div className="alert alert-error" role="alert">
              <div>
                <strong>{error}:</strong>
                <ul className="problem-list">
                  {problems.map((p) => (
                    <li key={p}>{p}</li>
                  ))}
                </ul>
              </div>
            </div>
          ) : (
            <ErrorAlert error={error} />
          )}
          <div className="stack">
            <button
              type="button"
              className="btn btn-primary"
              disabled={!ready || busy || !health?.can_send_notifications}
              title={!health?.can_send_notifications ? "No EDC configured" : undefined}
              onClick={() => submit(true)}
            >
              {busy ? "Sending…" : "Create and send"}
            </button>
            <button type="button" className="btn btn-secondary" disabled={!ready || busy} onClick={() => submit(false)}>
              Save as draft
            </button>
            {!health?.can_send_notifications && <span className="sub">No EDC configured: a draft can be saved, not sent.</span>}
          </div>
        </aside>
      </div>
    </>
  );
}

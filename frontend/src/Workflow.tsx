import { useState } from "react";
import {
  ArrowLeft,
  ChevronDown,
  ClipboardCheck,
  Clock3,
  Package,
  Send,
  ShieldCheck,
} from "lucide-react";
import { Action, api, canApprove, Channel, Data, dateLabel, Flow, inr, Intent } from "./api";
import { Paged } from "./Paged";

type OrderAction = Action & { received_at?: string; received_qty?: number };
const CHANGED = "This plan changed. Showing the latest version. Review it again.";

export function Badge({ status }: { status: string }) {
  const labels: Record<string, string> = {
    clarification: "Needs details",
    review: "Awaiting approval",
    completed: "Completed",
    partial: "Partially complete",
    running: "In progress",
    uncertain: "Needs reconciliation",
    draft: "Draft",
    submitted: "Submitted",
  };
  return <span className={"badge " + status}>{labels[status] || status}</span>;
}
export function Workflow({
  flow: f,
  data,
  channels,
  onChange,
  onBack,
}: {
  flow: Flow;
  data: Data;
  channels: Record<string, Channel>;
  onChange: (f: Flow) => void;
  onBack: () => void;
}) {
  const [editing, setEditing] = useState(f.status === "clarification"),
    [form, setForm] = useState<Intent>({ ...f.intent }),
    [excluded, setExcluded] = useState(f.excluded),
    [messages, setMessages] = useState({ ...f.messages }),
    [err, setErr] = useState(""),
    [busy, setBusy] = useState(false);
  const editable = ["clarification", "review"].includes(f.status);
  const owner = canApprove(data.user.role);
  const order: OrderAction | undefined = f.actions.order,
    stock = data.stock.find((s) => s.id === f.intent.sku);
  const receivable =
    !!order &&
    ["submitted", "delivered"].includes(order.status) &&
    !order.received_at;
  const retryable = Object.values(f.actions).some(
    (a) =>
      a.status === "failed" ||
      (a.status === "uncertain" &&
        (a.kind === "order" || !!channels[a.payload.channel!]?.confirmable)),
  );
  const sentBy = (a: Action) => {
    const ch = channels[a.payload.channel!];
    if (!ch) return "";
    return ch.live
      ? `${ch.medium} to ${a.payload.phone} via ${ch.provider}`
      : `Demo ${ch.medium}: nobody is contacted`;
  };
  const reminders = Object.values(f.actions).filter(
    (a) => a.kind === "reminder",
  );
  const reminderCounts = reminders.reduce<Record<string, number>>(
    (counts, action) => {
      counts[action.status] = (counts[action.status] || 0) + 1;
      return counts;
    },
    {},
  );
  async function change(op: string) {
    setBusy(true);
    setErr("");
    try {
      const updating = op === "edit";
      const next = await api<Flow>(
        "flows/" + f.id + (updating ? "" : "/" + op),
        updating ? "PUT" : "POST",
        updating
          ? { version: f.version, intent: form, excluded, messages }
          : { version: f.version },
      );
      setEditing(false);
      onChange(next);
    } catch (e) {
      // A conflict means someone else moved the flow on: show the latest version instead.
      const latest = await api<Flow>("flows/" + f.id).catch(() => null);
      if (
        latest &&
        (latest.version !== f.version ||
          latest.status !== f.status ||
          latest.events.length !== f.events.length)
      ) {
        setEditing(false);
        onChange(latest);
        setErr(CHANGED);
      } else {
        setErr((e as Error).message);
      }
    } finally {
      setBusy(false);
    }
  }
  function val<K extends keyof Intent>(k: K, v: Intent[K]) {
    setForm((s) => ({ ...s, [k]: v }));
  }
  function edit() {
    setForm({ ...f.intent });
    setExcluded(f.excluded);
    setMessages({ ...f.messages });
    setEditing(true);
  }
  const outcomes = (a: Action) => (
    <>
      {a.receipt && <code>{a.receipt.id}</code>}
      {a.error && <p className="error">{a.error}</p>}
      <Badge status={a.status} />
    </>
  );
  return (
    <div>
      <button className="back" onClick={onBack}>
        <ArrowLeft size={16} /> Orders
      </button>
      <div className="heading-row">
        <div>
          <div className="eyebrow">Details</div>
          <h1>
            {f.intent.purchase && f.intent.reminders
              ? "Stock order + udhaar reminders"
              : f.intent.purchase
                ? "Stock order"
                : f.intent.reminders
                  ? "Udhaar reminders"
                  : "Needs more details"}
          </h1>
        </div>
        <Badge status={f.status} />
      </div>
      <div className="request-quote">“{f.goal}”</div>
      {err && (
        <p role="alert" className="error">
          {err}
        </p>
      )}
      {f.issues.length > 0 && (
        <div className="notice">{f.issues.join(" ")}</div>
      )}
      {f.note && <p className="notice">{f.note}</p>}
      {editing && editable ? (
        <section className="panel">
          <h2>Change details</h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void change("edit");
            }}
          >
            <div className="checks">
              <label>
                <input
                  type="checkbox"
                  checked={form.purchase}
                  onChange={(e) => val("purchase", e.target.checked)}
                />{" "}
                Order stock
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={form.reminders}
                  onChange={(e) => val("reminders", e.target.checked)}
                />{" "}
                Send udhaar reminders
              </label>
            </div>
            {form.purchase && (
              <div className="form-grid">
                <label>
                  Item and pack
                  <select
                    value={form.sku || ""}
                    onChange={(e) => val("sku", e.target.value || null)}
                    required
                  >
                    <option value="">Choose an item</option>
                    {data.stock.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} · {s.pack}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Quantity mode
                  <select
                    value={form.mode}
                    onChange={(e) =>
                      val("mode", e.target.value as Intent["mode"])
                    }
                  >
                    <option value="buy">Buy this quantity</option>
                    <option value="target">Replenish to stock level</option>
                  </select>
                </label>
                <label>
                  {form.mode === "target" ? "Target stock level" : "Quantity"}
                  <input
                    type="number"
                    min="1"
                    max="100000"
                    required
                    value={form.quantity ?? ""}
                    onChange={(e) =>
                      val("quantity", e.target.value ? +e.target.value : null)
                    }
                  />
                </label>
                <label>
                  Delivery deadline
                  <input
                    type="date"
                    required
                    value={form.deadline || ""}
                    onChange={(e) => val("deadline", e.target.value || null)}
                  />
                </label>
              </div>
            )}
            {form.reminders && (
              <details>
                <summary>Recipients and message text</summary>
                <Paged
                  label="Recipients"
                  items={[
                    ...new Set(
                      data.invoices
                        .filter((i) => i.balance > 0 && i.due < data.today)
                        .map((i) => i.customer),
                    ),
                  ]}
                >{(ids) => ids.map((id) => {
                  const inv = data.invoices.find((i) => i.customer === id)!;
                  const preview = reminders.find(
                    (a) => a.payload.customer === id,
                  )?.payload.text;
                  return (
                    <div className="recipient" key={id}>
                      <label>
                        <input
                          type="checkbox"
                          checked={!excluded.includes(id)}
                          onChange={(e) =>
                            setExcluded(
                              e.target.checked
                                ? excluded.filter((x) => x !== id)
                                : [...excluded, id],
                            )
                          }
                        />{" "}
                        {inv.name}
                      </label>
                      {!excluded.includes(id) && (
                        <textarea
                          aria-label={"Message to " + inv.name}
                          placeholder="Use generated reminder"
                          maxLength={1500}
                          value={messages[id] ?? preview ?? ""}
                          onChange={(e) => {
                            const copy = { ...messages };
                            if (e.target.value) copy[id] = e.target.value;
                            else delete copy[id];
                            setMessages(copy);
                          }}
                        />
                      )}
                    </div>
                  );
                })}</Paged>
              </details>
            )}
            <div className="actions">
              <button className="primary" disabled={busy}>
                Save and review
              </button>
              <button type="button" onClick={() => setEditing(false)}>
                Close editor
              </button>
            </div>
          </form>
        </section>
      ) : (
        <>
          {order && (
            <section className="panel">
              <div className="section-title">
                <Package />
                <h2>Purchase order</h2>
              </div>
              <div className="facts">
                {Object.entries({
                  Supplier: order.payload.supplier,
                  Item: stock ? stock.name + " · " + stock.pack : f.intent.sku,
                  "Order quantity": order.payload.qty,
                  "Current stock": stock?.stock,
                  "Delivery date": dateLabel(order.payload.eta!),
                  "Total incl. fees": inr(order.payload.total!),
                }).map(([k, v]) => (
                  <div key={k}>
                    <small>{k}</small>
                    <strong>{v}</strong>
                  </div>
                ))}
              </div>
              <div className="row-end">{outcomes(order)}</div>
              {order.received_at ? (
                <p className="notice">
                  Received +{order.received_qty} on{" "}
                  {dateLabel(order.received_at)}
                </p>
              ) : (
                receivable &&
                owner && (
                  <div className="actions">
                    <button
                      className="primary"
                      disabled={busy}
                      onClick={() => change("receive")}
                    >
                      Mark goods received
                    </button>
                  </div>
                )
              )}
            </section>
          )}
          {reminders.length > 0 && (
            <section className="panel">
              <div className="section-title">
                <Send />
                <h2>Udhaar reminders</h2>
                <span className="count">{reminders.length}</span>
              </div>
              {!editable && (
                <p className="outcome-summary">
                  {Object.entries(reminderCounts)
                    .map(([status, count]) => count + " " + status)
                    .join(" · ")}
                </p>
              )}
              <Paged items={reminders} label="Reminders">{(page) => page.map((a) => (
                <details key={a.payload.customer}>
                  <summary>
                    <span>{a.payload.name}</span>
                    <span>
                      {inr(a.payload.balance!)} <Badge status={a.status} />{" "}
                      <ChevronDown size={14} />
                    </span>
                  </summary>
                  <p>{a.payload.text}</p>
                  {sentBy(a) && <p>{sentBy(a)}</p>}
                  {a.receipt && <code>{a.receipt.id}</code>}
                  {a.error && <p>{a.error}</p>}
                </details>
              ))}</Paged>
            </section>
          )}
          {editable && (
            <div className="actions">
              <button
                className="primary"
                disabled={busy || !owner || f.status !== "review"}
                onClick={() => change("approve")}
              >
                <ShieldCheck size={17} />
                Approve plan
              </button>
              {!f.sms && <button onClick={edit}>Edit plan</button>}
              <button disabled={busy} onClick={() => change("cancel")}>
                Cancel
              </button>
            </div>
          )}
          {editable && !owner && (
            <p className="notice">An owner must approve this plan.</p>
          )}
          {retryable &&
            owner && (
              <button
                className="primary"
                disabled={busy}
                onClick={() => change("retry")}
              >
                Retry failed actions
              </button>
            )}
        </>
      )}
      <section className="panel">
        <div className="section-title">
          <ClipboardCheck />
          <h2>Activity log</h2>
        </div>
        <Paged items={[...f.events].reverse()} label="Activity log">{(page) => page.map((e, i) => (
          <div className="audit" key={e.at + i}>
            <Clock3 size={15} />
            <span>
              {e.message}
              <small>{e.actor}</small>
            </span>
            <time>
              {new Date(e.at).toLocaleTimeString("en-IN", {
                hour: "2-digit",
                minute: "2-digit",
              })}
            </time>
          </div>
        ))}</Paged>
      </section>
    </div>
  );
}

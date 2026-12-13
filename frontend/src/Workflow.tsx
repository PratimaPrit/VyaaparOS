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
import { Action, api, canApprove, Channel, Data, dateLabel, Flow, inr, Intent, type Offer, packCount, packNoun, packParts, packTotal, type Stock } from "./api";
import { Paged } from "./Paged";

type OrderAction = Action & { received_at?: string; received_qty?: number };
/** The "Item and pack" option that opens the new-item fields. */
const NEW_ITEM = "__new__";
type NewItem = { name: string; pack: string; supplier: string; price: string };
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
    [busy, setBusy] = useState(false),
    // Quantity typed in packs, or in the pack's own unit (kg, L, g, ml); orders are always whole packs.
    [byMeasure, setByMeasure] = useState(false),
    [measureText, setMeasureText] = useState(""),
    // Owner/admin typing an item that is not in inventory yet (with the supplier's quote).
    [newItem, setNewItem] = useState<NewItem | null>(null),
    // The item this form created, listed until the reloaded dashboard has it.
    [added, setAdded] = useState<Stock | null>(null);
  const editable = ["clarification", "review"].includes(f.status);
  const owner = canApprove(data.user.role);
  const items = added && !data.stock.some((s) => s.id === added.id) ? [...data.stock, added] : data.stock;
  const order: OrderAction | undefined = f.actions.order,
    stock = items.find((s) => s.id === f.intent.sku),
    // The item picked (or being typed) in the edit form, for the quantity's unit.
    formStock: Stock | undefined = newItem
      ? newItem.pack.trim()
        ? { id: "", name: newItem.name, pack: newItem.pack.trim(), stock: 0, threshold: 0 }
        : undefined
      : items.find((s) => s.id === form.sku),
    formPack = formStock ? packParts(formStock.pack) : null,
    measured = byMeasure && formPack ? Number(measureText) : NaN;
  /** Whole packs covering an amount in the pack's unit, rounded up (a 12 kg order of 5 kg bags is 3 bags). */
  const packsFor = (amount: number) => (formPack && amount > 0 ? Math.ceil(amount / formPack.amount - 1e-9) : null);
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
    let intent = form;
    if (op === "edit" && form.purchase && newItem) {
      // Add the typed item (0 stock, the owner's quote as its only offer), then plan with its sku.
      try {
        const created = await api<{ stock: Stock; offer: Offer }>("stock/new-item", "POST", {
          name: newItem.name.trim(),
          pack: newItem.pack.trim(),
          supplier: newItem.supplier.trim(),
          unit_paise: Math.round(Number(newItem.price) * 100),
        });
        intent = { ...form, sku: created.stock.id };
        setAdded(created.stock);
        setNewItem(null);
        setForm(intent);
      } catch (e) {
        // Typed values stay; a 409 duplicate says to pick the item from the list.
        setErr((e as Error).message);
        setBusy(false);
        return;
      }
    }
    try {
      const updating = op === "edit";
      const next = await api<Flow>(
        "flows/" + f.id + (updating ? "" : "/" + op),
        updating ? "PUT" : "POST",
        updating
          ? { version: f.version, intent, excluded, messages }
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
    setNewItem(null);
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
                    value={newItem ? NEW_ITEM : form.sku || ""}
                    onChange={(e) => {
                      // A different pack size: the typed kg no longer maps to these packs.
                      setByMeasure(false);
                      const adding = e.target.value === NEW_ITEM;
                      setNewItem(adding ? newItem ?? { name: "", pack: "", supplier: "", price: "" } : null);
                      val("sku", adding ? null : e.target.value || null);
                    }}
                    required
                  >
                    <option value="">Choose an item</option>
                    {items.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.name} · {s.pack} ({packCount(s.pack, s.stock)} in stock)
                      </option>
                    ))}
                    {/* Only the owner (or the admin) may add items; the server refuses staff too. */}
                    {owner && <option value={NEW_ITEM}>+ Add a new item…</option>}
                  </select>
                </label>
                {owner && newItem && (
                  <fieldset className="new-item">
                    <legend>New item</legend>
                    <label>
                      Item name
                      <input
                        required
                        maxLength={60}
                        value={newItem.name}
                        onChange={(e) => setNewItem({ ...newItem, name: e.target.value })}
                      />
                    </label>
                    <label>
                      Pack size
                      <input
                        required
                        maxLength={60}
                        placeholder="10 kg bag"
                        value={newItem.pack}
                        onChange={(e) => {
                          setByMeasure(false);
                          setNewItem({ ...newItem, pack: e.target.value });
                        }}
                      />
                    </label>
                    <label>
                      Supplier
                      <input
                        required
                        maxLength={60}
                        value={newItem.supplier}
                        onChange={(e) => setNewItem({ ...newItem, supplier: e.target.value })}
                      />
                    </label>
                    <label>
                      Price per pack (₹)
                      <input
                        type="number"
                        required
                        min="0.01"
                        max="1000000"
                        step="0.01"
                        value={newItem.price}
                        onChange={(e) => setNewItem({ ...newItem, price: e.target.value })}
                      />
                    </label>
                  </fieldset>
                )}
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
                <div className="qty-field">
                  <span className="qty-label">{form.mode === "target" ? "Target stock level" : "Quantity"}</span>
                  <div className="qty-row">
                    {byMeasure && formPack ? (
                      <input
                        aria-label={"Quantity in " + formPack.unit}
                        type="number"
                        min="0.001"
                        step="any"
                        required
                        value={measureText}
                        onChange={(e) => {
                          setMeasureText(e.target.value);
                          val("quantity", packsFor(Number(e.target.value)));
                        }}
                      />
                    ) : (
                      <input
                        aria-label={"Quantity in " + (formStock ? packNoun(formStock.pack, 2) : "packs")}
                        type="number"
                        min="1"
                        max="100000"
                        required
                        value={form.quantity ?? ""}
                        onChange={(e) =>
                          val("quantity", e.target.value ? +e.target.value : null)
                        }
                      />
                    )}
                    <select
                      aria-label="Quantity unit"
                      value={byMeasure && formPack ? "measure" : "pack"}
                      disabled={!formPack}
                      onChange={(e) => {
                        const measure = e.target.value === "measure";
                        setByMeasure(measure);
                        if (measure && formPack)
                          setMeasureText(form.quantity ? String(+(form.quantity * formPack.amount).toFixed(3)) : "");
                      }}
                    >
                      <option value="pack">{formStock ? packNoun(formStock.pack, 2) : "packs"}</option>
                      {formPack && <option value="measure">{formPack.unit}</option>}
                    </select>
                  </div>
                  {formStock && form.quantity ? (
                    <small className="qty-hint">
                      {form.mode === "target"
                        ? `Order enough to have ${packCount(formStock.pack, form.quantity)} in stock (now ${packCount(formStock.pack, formStock.stock)}).`
                        : `${packCount(formStock.pack, form.quantity)} of ${formStock.pack}` +
                          (packTotal(formStock.pack, form.quantity) ? ` = ${packTotal(formStock.pack, form.quantity)}` : "")}
                      {formPack && measured > 0 && measured !== form.quantity * formPack.amount
                        ? ` (rounded up from ${+measured.toFixed(3)} ${formPack.unit}; orders are whole ${packNoun(formStock.pack, 2)})`
                        : ""}
                    </small>
                  ) : null}
                </div>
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
                  "Order quantity": stock
                    ? packCount(stock.pack, order.payload.qty!) +
                      (packTotal(stock.pack, order.payload.qty!) ? ` (${packTotal(stock.pack, order.payload.qty!)})` : "")
                    : order.payload.qty,
                  "Current stock": stock ? packCount(stock.pack, stock.stock) : undefined,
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
                  Received +{stock ? packCount(stock.pack, order.received_qty!) : order.received_qty} on{" "}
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

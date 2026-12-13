import { useRef, useState } from "react";
import { BellRing, CircleAlert, CircleCheck, Plus, ReceiptText, Search, Trash2 } from "lucide-react";
import { api, billTotal, canApprove, dateLabel, inr, lineTotal, measure, onHand, type Bill, type Data, type Invoice, type Stock } from "./api";
import { InvoiceCapture } from "./InvoiceCapture";
import { Paged } from "./Paged";

/** `loose`: quantity is in kg (or L) and `unit` is the price per kg; otherwise packs and price per pack. */
type Row = { key: string; sku: string; quantity: string; unit: string; loose: boolean };
type Filter = "All" | "Paid" | "Overdue";

const paise = (rupees: string) => Math.round(Number(rupees) * 100);
const digits = (s: string) => s.replace(/\D/g, "");
type Customer = { id: string; name: string; phone: string };
const blank = (): Row => ({ key: crypto.randomUUID(), sku: "", quantity: "1", unit: "", loose: false });
const grams = (kg: string) => Math.round(Number(kg) * 1000) || 0;
/** Default price for a line: the pack's selling price, or that price per kg when sold loose. */
const price = (s: Stock | undefined, loose: boolean) =>
  s?.price === undefined ? "" : ((loose ? (s.price * 1000) / s.pack_size! : s.price) / 100).toFixed(2);
const lineOf = (r: Row) => ({ quantity: r.loose ? grams(r.quantity) / 1000 : Number(r.quantity) || 0, unit_paise: paise(r.unit || "0") });

export function Billing({ data, onChanged, onView, onAlert, onDetails }: {
  data: Data;
  onChanged: () => Promise<unknown>;
  onView: (id: string) => void;
  /** Send alert: overdue details with the SMS reminder. */
  onAlert: (invoice: Invoice) => void;
  /** Overdue badge: overdue details only. */
  onDetails: (invoice: Invoice) => void;
}) {
  const owner = canApprove(data.user.role);
  // Fetched with `dashboard?billing=true`, so rows carry items and dates.
  const bills = data.invoices as Bill[];
  const stock = new Map(data.stock.map(s => [s.id, s]));
  // Latest name and phone per customer id (invoice ids grow over time).
  const customers = new Map<string, Customer>();
  for (const b of [...bills].sort((a, b) => a.id.localeCompare(b.id))) {
    const prev = customers.get(b.customer);
    customers.set(b.customer, { id: b.customer, name: b.name, phone: b.phone || prev?.phone || "" });
  }

  const [customer, setCustomer] = useState("");
  const [lookup, setLookup] = useState("");
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");
  const [rows, setRows] = useState<Row[]>(() => [blank()]);
  const [filter, setFilter] = useState<Filter>("All");
  const [search, setSearch] = useState("");
  const [busy, setBusy] = useState<string>("");
  const [error, setError] = useState("");
  // A failed row action (Mark paid), shown in that bill's row.
  const [rowError, setRowError] = useState<{ id: string; message: string } | null>(null);
  const [notice, setNotice] = useState("");
  const form = useRef<HTMLFormElement>(null);
  // One id per bill attempt: a double-click or retry cannot bill twice.
  const requestId = useRef(crypto.randomUUID());

  const paid = bills.filter(b => b.balance <= 0);
  const unpaid = bills.filter(b => b.balance > 0);
  // Packs and loose grams wanted per item; loose sales use the open pack, then open sealed ones.
  const wanted = new Map<string, { packs: number; loose: number }>();
  for (const r of rows) {
    if (!r.sku) continue;
    const w = wanted.get(r.sku) ?? { packs: 0, loose: 0 };
    if (r.loose) w.loose += grams(r.quantity); else w.packs += Number(r.quantity) || 0;
    wanted.set(r.sku, w);
  }
  const short = [...wanted].filter(([sku, w]) => {
    const s = stock.get(sku);
    return !s || w.packs > s.stock || (w.loose > 0 && w.packs * (s.pack_size ?? 0) + w.loose > onHand(s));
  });
  const total = rows.reduce((sum, r) => sum + lineTotal(lineOf(r)), 0);

  function update(index: number, patch: Partial<Row>) {
    setRows(rs => rs.map((r, i) => (i === index ? { ...r, ...patch } : r)));
  }

  async function run(label: string, action: () => Promise<string>, row = false) {
    setBusy(label); setError(""); setRowError(null); setNotice("");
    try {
      const message = await action();
      setNotice(message);
      await onChanged();
    } catch (e) {
      const message = (e as Error).message;
      if (row) setRowError({ id: label, message });
      else setError(message);
    }
    finally {setBusy("");}
  }

  function save(isPaid: boolean) {
    if (!form.current?.reportValidity() || short.length || busy) return;
    void run(isPaid ? "paid" : "unpaid", async () => {
      const bill = await api<Bill>("bills", "POST", {
        request_id: requestId.current,
        ...(customer ? { customer } : { name, phone }),
        items: rows.map(r => r.loose
          ? { sku: r.sku, loose: grams(r.quantity), unit_paise: paise(r.unit) }
          : { sku: r.sku, quantity: Number(r.quantity), unit_paise: paise(r.unit) }),
        paid: isPaid,
      });
      requestId.current = crypto.randomUUID();
      setCustomer(""); setLookup(""); setName(""); setPhone(""); setRows([blank()]);
      return `Saved ${bill.id} for ${bill.name}: ${inr(billTotal(bill))}, ${isPaid ? "paid" : "marked overdue"}.`;
    });
  }

  function markPaid(b: Bill) {
    void run(b.id, async () => {
      await api<Bill>("invoices/" + encodeURIComponent(b.id) + "/paid", "POST");
      return `${b.id} marked paid.`;
    }, true);
  }

  const query = search.trim().toLowerCase();
  const queryDigits = digits(query);
  const shown = (filter === "Paid" ? paid : filter === "Overdue" ? unpaid : bills)
    .filter(b => !query
      || (b.name + " " + b.id + " " + b.customer).toLowerCase().includes(query)
      || (queryDigits.length >= 3 && digits(b.phone || customers.get(b.customer)?.phone || "").includes(queryDigits)))
    .sort((a, b) => (b.issued ?? b.due).localeCompare(a.issued ?? a.due) || b.id.localeCompare(a.id));

  return (
    <>
      <section className="bill-summary">
        <div>
          <span><span className="metric-icon"><CircleCheck size={18} /></span>Paid bills</span>
          <b>{inr(paid.reduce((sum, b) => sum + billTotal(b), 0))}</b>
          <small>{paid.length} {paid.length === 1 ? "bill" : "bills"} paid</small>
        </div>
        <div>
          <span><span className="metric-icon"><CircleAlert size={18} /></span>Unpaid / overdue</span>
          <b>{inr(unpaid.reduce((sum, b) => sum + b.balance, 0))}</b>
          <small>{unpaid.length} {unpaid.length === 1 ? "bill" : "bills"} outstanding</small>
        </div>
      </section>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="bill-notice" role="status">{notice}</p>}
      <section className="panel">
        <div className="section-title">
          <ReceiptText size={20} />
          <h2>New bill</h2>
        </div>
        {!owner ? (
          <p className="notice" role="note">Only the shop owner records bills and marks them paid. You can view bills and draft alerts for the owner.</p>
        ) : (
          <form ref={form} className="bill-form" onSubmit={e => e.preventDefault()}>
            <div className="bill-customer">
              {customer ? (
                <div className="bill-picked" role="status">
                  <span>
                    Billing <strong>{customers.get(customer)?.name}</strong> ({customer})
                    {customers.get(customer)?.phone && <> · {customers.get(customer)!.phone}</>}
                  </span>
                  <button type="button" className="link" onClick={() => { setCustomer(""); setLookup(""); }}>Change</button>
                </div>
              ) : (
                <div className="bill-lookup">
                  <label>Find customer by mobile number
                    <span className="search">
                      <Search size={16} />
                      <input type="tel" inputMode="tel" autoComplete="off" placeholder="e.g. 98765 43210"
                        value={lookup} onChange={e => setLookup(e.target.value)} />
                    </span>
                  </label>
                  {digits(lookup).length >= 3 && (() => {
                    // Mobile only (names can repeat): any run of 3+ digits; spaces, +91 and dashes are ignored.
                    const found = [...customers.values()].filter(c => digits(c.phone).includes(digits(lookup))).slice(0, 6);
                    return found.length ? (
                      <ul className="bill-matches" aria-label="Matching customers">
                        {found.map(c => (
                          <li key={c.id}>
                            <button type="button" onClick={() => { setCustomer(c.id); setLookup(""); }}>
                              <strong>{c.phone}</strong> <small>{c.name} · {c.id}</small>
                            </button>
                          </li>
                        ))}
                      </ul>
                    ) : (
                      <p className="muted bill-nomatch">
                        No customer has this mobile number. Add them as a new customer below.{" "}
                        <button type="button" className="link" onClick={() => setPhone(lookup.trim())}>
                          Use “{lookup.trim()}”
                        </button>
                      </p>
                    );
                  })()}
                </div>
              )}
              {!customer && <>
                <label>Name
                  <input required maxLength={100} autoComplete="off" value={name} onChange={e => setName(e.target.value)} />
                </label>
                <label>Mobile (optional; needed to find them later)
                  <input type="tel" maxLength={35} placeholder="+91…" autoComplete="off" value={phone}
                    onChange={e => setPhone(e.target.value)} />
                </label>
              </>}
            </div>
            <fieldset className="bill-items">
              <legend>Items</legend>
              {rows.map((row, index) => {
                const item = stock.get(row.sku);
                const over = short.some(([sku]) => sku === row.sku);
                return (
                  <div key={row.key} className="bill-item">
                    <select aria-label={"Item " + (index + 1)} required value={row.sku}
                      onChange={e => {
                        const s = stock.get(e.target.value);
                        update(index, { sku: e.target.value, loose: false, quantity: "1", unit: price(s, false) });
                      }}>
                      <option value="">Choose item</option>
                      {data.stock.map(s => (
                        <option key={s.id} value={s.id} disabled={s.stock < 1 && !s.loose}>
                          {s.name} ({s.pack}) · {s.stock} left
                          {s.loose ? ` + ${measure(s.loose, s.loose_unit)} open` : ""}
                          {s.price !== undefined ? " · " + inr(s.price) : ""}
                        </option>
                      ))}
                    </select>
                    {item?.pack_size ? (
                      <select aria-label={"Item " + (index + 1) + " sold as"} value={row.loose ? "loose" : "pack"}
                        onChange={e => {
                          const loose = e.target.value === "loose";
                          update(index, { loose, quantity: "1", unit: price(item, loose) });
                        }}>
                        <option value="pack">Whole {item.pack.replace(/^[\d.]+\s*\w+\s*/, "") || "pack"}</option>
                        <option value="loose">Loose ({item.loose_unit})</option>
                      </select>
                    ) : <span />}
                    <input aria-label={"Item " + (index + 1) + " quantity" + (row.loose ? " in " + item?.loose_unit : "")}
                      type="number" required value={row.quantity} onChange={e => update(index, { quantity: e.target.value })}
                      {...(row.loose
                        ? { min: 0.05, step: 0.01, max: item ? onHand(item) / 1000 : undefined }
                        : { min: 1, step: 1, max: item?.stock })} />
                    <input aria-label={"Item " + (index + 1) + (row.loose ? " price per " + item?.loose_unit : " unit price") + " in rupees"}
                      type="number" min={0} step={0.01} required
                      value={row.unit} onChange={e => update(index, { unit: e.target.value })} />
                    <span className="bill-line">{inr(lineTotal(lineOf(row)))}</span>
                    <button type="button" className="link" aria-label={"Remove item " + (index + 1)} disabled={rows.length === 1}
                      onClick={() => setRows(rs => rs.filter((_, i) => i !== index))}><Trash2 size={15} /></button>
                    {over && item && <small className="bill-short">
                      Only {row.loose ? measure(onHand(item), item.loose_unit) : item.stock} left of {item.name} ({item.pack}).
                    </small>}
                    {row.loose && item && <small className="bill-hint">
                      Price per {item.loose_unit}. Comes from the open {item.pack.replace(/^[\d.]+\s*\w+\s*/, "") || "pack"} first
                      {item.loose ? ` (${measure(item.loose, item.loose_unit)} left in it)` : ""}, then a new one is opened.
                    </small>}
                  </div>
                );
              })}
              <button type="button" className="link" onClick={() => setRows(rs => [...rs, blank()])}>
                <Plus size={15} /> Add item
              </button>
            </fieldset>
            <div className="bill-actions">
              <strong>Total {inr(total)}</strong>
              <button type="button" className="primary" disabled={!!busy || short.length > 0} onClick={() => save(true)}>
                {busy === "paid" ? "Saving…" : "Paid"}
              </button>
              <button type="button" disabled={!!busy || short.length > 0} onClick={() => save(false)}>
                {busy === "unpaid" ? "Saving…" : "Not paid (overdue)"}
              </button>
            </div>
          </form>
        )}
      </section>
      <section className="panel">
        <div className="section-title">
          <h2>Bills</h2>
          <InvoiceCapture owner={owner} onSaved={() => { void onChanged().catch(e => setError(e.message)); }} />
          <label className="search">
            <Search size={16} />
            <input aria-label="Search bills" placeholder="Search" value={search} onChange={e => setSearch(e.target.value)} />
          </label>
          <div className="bill-filters" role="group" aria-label="Filter bills">
            {(["All", "Paid", "Overdue"] as const).map(f => (
              <button key={f} aria-pressed={filter === f} className={filter === f ? "current" : ""} onClick={() => setFilter(f)}>
                {f} {f === "All" ? bills.length : f === "Paid" ? paid.length : unpaid.length}
              </button>
            ))}
          </div>
        </div>
        <Paged items={shown} reset={filter + "|" + query} label="Bills">{page => (
        <div className="table-scroll">
          <table className="stack-table">
            <thead>
              <tr>{["Invoice", "Customer", "Date", "Total", "Balance", "Status", ""].map(s => <th key={s}>{s}</th>)}</tr>
            </thead>
            <tbody>
              {page.map(b => (
                <tr key={b.id}>
                  <td data-label="Invoice">
                    <button className="invoice-number" aria-label={"View invoice " + b.id} onClick={() => onView(b.id)}>
                      {b.id}
                    </button>
                  </td>
                  <td data-label="Customer"><strong>{b.name}</strong> <small className="muted">{b.customer}</small></td>
                  <td data-label="Date">{dateLabel(b.issued ?? b.due)}</td>
                  <td data-label="Total">{inr(billTotal(b))}</td>
                  <td data-label="Balance">{inr(b.balance)}</td>
                  <td data-label="Status">
                    {b.balance > 0 && b.due < data.today ? (
                      <button className="badge review overdue-button" aria-haspopup="dialog"
                        aria-label={"Overdue details for " + b.id} onClick={() => onDetails(b)}>
                        Overdue
                      </button>
                    ) : (
                      <span className={"badge " + (b.balance > 0 ? "review" : "completed")}>
                        {b.balance <= 0 ? "Paid" : b.due === data.today ? "Due today" : "Due " + dateLabel(b.due)}
                      </span>
                    )}
                  </td>
                  <td className="bill-row-cell"><div className="bill-row-actions">
                    {owner && b.balance > 0 && (
                      <button className="link" disabled={!!busy} aria-label={"Mark " + b.id + " paid"} onClick={() => markPaid(b)}>
                        <CircleCheck size={15} /> {busy === b.id ? "Saving…" : "Mark paid"}
                      </button>
                    )}
                    {b.balance > 0 && b.due <= data.today && (
                      <button className="link" aria-haspopup="dialog" aria-label={(owner ? "Send alert for " : "Draft alert for ") + b.id}
                        onClick={() => onAlert(b)}>
                        <BellRing size={15} /> {owner ? "Send alert" : "Draft alert"}
                      </button>
                    )}
                  </div>
                  {rowError?.id === b.id && <p className="error bill-row-error" role="alert">{rowError.message}</p>}
                  </td>
                </tr>
              ))}
              {!shown.length && (
                <tr><td colSpan={7} className="muted">
                  {query ? "No bills match your search." : `No ${filter === "All" ? "" : filter.toLowerCase() + " "}bills yet.`}
                </td></tr>
              )}
            </tbody>
          </table>
        </div>
        )}</Paged>
      </section>
    </>
  );
}

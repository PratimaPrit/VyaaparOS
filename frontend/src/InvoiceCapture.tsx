import { useEffect, useRef, useState } from "react";
import { Camera, Plus, Trash2, X } from "lucide-react";
import { api, inr, type Capture, type CapturedInvoice } from "./api";

const TYPES: Record<string, string> = {
  "image/jpeg": "image/jpeg",
  "image/png": "image/png",
  "image/webp": "image/webp",
  "image/heic": "image/heic",
  "image/heif": "image/heic",
};
const MAX_BYTES = 8 * 1024 * 1024;
type FieldKey = "name" | "id" | "issued" | "due" | "balance" | "phone";
const FIELD_LABELS: Record<FieldKey, string> = {
  name: "customer name",
  id: "invoice number",
  issued: "issue date",
  due: "due date",
  balance: "balance",
  phone: "phone number",
};

type Row = { key: string; description: string; pack: string; quantity: string; unit: string };
type Form = {
  id: string;
  name: string;
  issued: string;
  due: string;
  phone: string;
  balance: string;
  items: Row[];
};

const paise = (rupees: string) => Math.round(Number(rupees) * 100);

function mimeOf(file: File) {
  if (TYPES[file.type]) return TYPES[file.type];
  return /\.(heic|heif)$/i.test(file.name) ? "image/heic" : "";
}

function base64(file: File) {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] || "");
    reader.onerror = () => reject(new Error("Could not read the photo. Choose it again."));
    reader.readAsDataURL(file);
  });
}

export function InvoiceCapture({ owner, onSaved }: { owner: boolean; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button className="primary capture-action" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        <Camera size={16} /> Capture invoice
      </button>
      {open && <CaptureDialog owner={owner} onSaved={onSaved} onClose={() => setOpen(false)} />}
    </>
  );
}

function CaptureDialog({ owner, onSaved, onClose }: { owner: boolean; onSaved: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState("");
  const [previewFailed, setPreviewFailed] = useState(false);
  const [capture, setCapture] = useState<Capture>();
  const [form, setForm] = useState<Form>();
  const [confirmed, setConfirmed] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState<"" | "reading" | "saving">("");
  const [error, setError] = useState("");
  const [saved, setSaved] = useState<CapturedInvoice>();
  const request = useRef(0);

  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);
  useEffect(() => () => {if (preview) URL.revokeObjectURL(preview);}, [preview]);

  async function choose(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    const mime_type = mimeOf(file);
    setError(""); setCapture(undefined); setForm(undefined); setConfirmed(new Set()); setSaved(undefined);
    if (!mime_type) {setError("Use a JPEG, PNG, WebP or HEIC photo."); return;}
    if (file.size > MAX_BYTES) {setError("The photo is larger than 8 MB. Retake it at a lower resolution."); return;}
    setPreview(URL.createObjectURL(file)); setPreviewFailed(false);
    const id = ++request.current;
    setBusy("reading");
    try {
      const result = await api<Capture>("invoices/capture", "POST", { image: await base64(file), mime_type });
      if (id !== request.current) return;
      const d = result.draft;
      setCapture(result);
      setForm({
        id: d.id, name: d.name, issued: d.issued, due: d.due, phone: d.phone, balance: (d.balance / 100).toFixed(2),
        items: d.items.map((item, i) => ({
          key: "items." + i, description: item.description, pack: item.pack,
          quantity: String(item.quantity), unit: (item.unit_paise / 100).toFixed(2),
        })),
      });
    } catch (err) {
      if (id === request.current) setError((err as Error).message);
    } finally {
      if (id === request.current) setBusy("");
    }
  }

  const low = (key: string) => capture?.confidence[key] === "low";
  const pending = form
    ? [...Object.keys(FIELD_LABELS), ...form.items.map(i => i.key)].filter(k => low(k) && !confirmed.has(k))
    : [];
  const itemsTotal = form?.items.reduce((sum, i) => sum + (Number(i.quantity) || 0) * paise(i.unit || "0"), 0) ?? 0;

  function update(patch: Partial<Form>) {setForm(f => f && { ...f, ...patch });}
  function updateRow(index: number, patch: Partial<Row>) {
    setForm(f => f && { ...f, items: f.items.map((row, i) => (i === index ? { ...row, ...patch } : row)) });
  }
  function toggle(key: string, on: boolean) {
    setConfirmed(prev => {
      const next = new Set(prev);
      if (on) next.add(key); else next.delete(key);
      return next;
    });
  }

  // A plain render helper, not a component: a nested component type would remount the checkbox each render.
  function confirmBox(field: string, label: string) {
    if (!low(field)) return null;
    return (
      <label className="confirm-check">
        <input type="checkbox" checked={confirmed.has(field)} aria-label={"Confirm " + label}
          onChange={e => toggle(field, e.target.checked)} />
        I checked this value
      </label>
    );
  }

  function field(key: FieldKey, label: string, input: React.InputHTMLAttributes<HTMLInputElement>) {
    return (
      <div className={"capture-field" + (low(key) ? " low-confidence" : "")}>
        <label>{label}
          <input {...input} value={form![key]} onChange={e => update({ [key]: e.target.value })} />
        </label>
        {confirmBox(key, FIELD_LABELS[key])}
      </div>
    );
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!form || !capture || !owner || pending.length || busy) return;
    setBusy("saving"); setError("");
    try {
      const invoice = await api<CapturedInvoice>("invoices", "POST", {
        id: form.id.trim(),
        name: form.name,
        issued: form.issued || null,
        due: form.due,
        phone: form.phone,
        balance: paise(form.balance),
        photo: capture.photo,
        items: form.items.map(i => ({
          description: i.description, pack: i.pack, quantity: Number(i.quantity), unit_paise: paise(i.unit),
        })),
      });
      setSaved(invoice);
      onSaved();
    } catch (err) {setError((err as Error).message);}
    finally {setBusy("");}
  }

  return (
    <dialog ref={dialog} className="invoice-capture" aria-labelledby="capture-heading" onClose={onClose}>
      <div className="invoice-toolbar">
        <h2 id="capture-heading">Capture invoice</h2>
        <button autoFocus aria-label="Close invoice capture" onClick={() => dialog.current?.close()}><X size={18} /></button>
      </div>
      <div className="capture-body">
        <div className="capture-photo">
          <label className="capture-picker">
            <Camera size={18} /> {preview ? "Retake or choose another photo" : "Take or choose a photo of the invoice"}
            <input type="file" accept="image/*" disabled={!!busy} onChange={choose} />
          </label>
          {preview && (previewFailed
            ? <p className="muted">Preview is not available for this format. The photo was still uploaded.</p>
            : <img src={preview} alt="Invoice photo" onError={() => setPreviewFailed(true)} />)}
        </div>
        <div className="capture-details">
          {error && <p className="error" role="alert">{error}</p>}
          {busy === "reading" && <p role="status">Reading invoice…</p>}
          {!preview && !error && <p className="muted">Gemini reads the customer, dates, items and balance. You confirm anything it is unsure about before saving.</p>}
          {saved ? (
            <div role="status" className="capture-saved">
              <p>Saved invoice {saved.id} for {saved.name} ({saved.customer}), balance {inr(saved.balance)}.</p>
              <button className="primary" onClick={() => dialog.current?.close()}>Done</button>
            </div>
          ) : form && capture && (
            <form onSubmit={save}>
              {capture.notes.length > 0 && (
                <ul className="capture-notes">{capture.notes.map((n, i) => <li key={i}>{n}</li>)}</ul>
              )}
              {field("name", "Customer name", { required: true, maxLength: 100, autoComplete: "off" })}
              {capture.draft.customer && form.phone === capture.draft.phone &&
                <small className="muted">Mobile matches existing customer {capture.draft.customer}.</small>}
              {field("id", "Invoice number", { required: true, maxLength: 40, pattern: "[A-Za-z0-9][A-Za-z0-9._\\-]{0,39}",
                title: "Letters, digits, dot, dash or underscore", autoComplete: "off" })}
              <div className="capture-dates">
                {field("issued", "Issue date", { type: "date" })}
                {field("due", "Due date", { type: "date", required: true, min: form.issued || undefined })}
              </div>
              {field("phone", "Customer mobile (optional)", { type: "tel", maxLength: 35, placeholder: "+91…", autoComplete: "off" })}
              <fieldset className="capture-items">
                <legend>Items</legend>
                {form.items.map((row, index) => (
                  <div key={row.key} className={"capture-item" + (low(row.key) ? " low-confidence" : "")}>
                    <input aria-label={"Item " + (index + 1) + " description"} placeholder="Item" required maxLength={120}
                      value={row.description} onChange={e => updateRow(index, { description: e.target.value })} />
                    <input aria-label={"Item " + (index + 1) + " pack"} placeholder="Pack" maxLength={60}
                      value={row.pack} onChange={e => updateRow(index, { pack: e.target.value })} />
                    <input aria-label={"Item " + (index + 1) + " quantity"} type="number" min={1} step={1} required
                      value={row.quantity} onChange={e => updateRow(index, { quantity: e.target.value })} />
                    <input aria-label={"Item " + (index + 1) + " unit price in rupees"} type="number" min={0} step={0.01} required
                      value={row.unit} onChange={e => updateRow(index, { unit: e.target.value })} />
                    <button type="button" className="link" aria-label={"Remove item " + (index + 1)}
                      onClick={() => update({ items: form.items.filter((_, i) => i !== index) })}><Trash2 size={15} /></button>
                    {confirmBox(row.key, "item " + (index + 1))}
                  </div>
                ))}
                <button type="button" className="link" onClick={() => update({
                  items: [...form.items, { key: "new-" + crypto.randomUUID(), description: "", pack: "", quantity: "1", unit: "" }],
                })}><Plus size={15} /> Add item</button>
              </fieldset>
              {field("balance", "Balance due (₹)", { type: "number", min: 0, step: 0.01, required: true })}
              {form.items.length > 0 && itemsTotal !== paise(form.balance || "0") &&
                <small className="muted">Items add up to {inr(itemsTotal)}; the balance is {inr(paise(form.balance || "0"))}.</small>}
              {!owner ? (
                <p className="notice" role="note">Only the shop owner can save captured invoices. Review the values and ask the owner to save it.</p>
              ) : (
                <>
                  {pending.length > 0 && (
                    <p className="muted" role="status">Confirm {pending.length} highlighted {pending.length === 1 ? "value" : "values"} to save.</p>
                  )}
                  <button className="primary" disabled={!!busy || pending.length > 0}>
                    {busy === "saving" ? "Saving…" : "Save invoice"}
                  </button>
                </>
              )}
            </form>
          )}
        </div>
      </div>
    </dialog>
  );
}

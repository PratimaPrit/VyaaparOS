import { useEffect, useRef, useState } from "react";
import { MessageSquare, X } from "lucide-react";
import { api, type Channel, type Flow, type Invoice } from "./api";

const fullDate = new Intl.DateTimeFormat("en-IN", {
  day: "numeric", month: "long", year: "numeric", timeZone: "UTC",
});

type Preview = {channel: Channel; invoice: Invoice; phone: string; text: string; eligible: boolean};

export function OverdueDetails({ invoice, today, owner, sms = true, onSaved, onReview, onClose }: {
  invoice: Invoice;
  today: string;
  owner: boolean;
  /** false: overdue facts only (the Overdue badge); true: with the SMS reminder (Send alert). */
  sms?: boolean;
  onSaved: () => void;
  onReview: (f: Flow) => void;
  onClose: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [preview, setPreview] = useState<Preview>();
  const [phone, setPhone] = useState("");
  const [flow, setFlow] = useState<Flow>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [requestId] = useState(() => crypto.randomUUID());
  const path = "invoices/" + encodeURIComponent(invoice.id) + "/sms";
  useEffect(() => {
    if (!sms) return;
    let closed = false;
    api<Preview>(path).then(result => {
      if (!closed) { setPreview(result); setPhone(result.phone); }
    }).catch(e => {if (!closed) setError(e.message);});
    return () => {closed = true;};
  }, [path, sms]);
  useEffect(() => {
    if (flow?.status !== "running") return;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;
    const id = flow.id;
    async function track() {
      try {
        const next = await api<Flow>("flows/" + id);
        if (closed) return;
        setFlow(next);
        if (next.status === "running") timer = setTimeout(track, 700);
      } catch (e) {if (!closed) setError((e as Error).message);}
    }
    void track();
    return () => {closed = true; clearTimeout(timer);};
  }, [flow?.id, flow?.status]);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!preview || busy || flow) return;
    setBusy(true); setError("");
    try {
      const result = await api<Flow>(path, "POST", {request_id: requestId, customer:preview.invoice.customer,
        channel:preview.channel.name, phone, text:preview.text, send:owner});
      setFlow(result); onSaved();
    } catch (e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  useEffect(() => {
    const element = dialog.current!;
    element.showModal();
    return () => element.close();
  }, []);

  // The API supplies both as ISO calendar dates in the shop's timezone.
  const due = Date.parse(invoice.due);
  const asOf = Date.parse(today);
  const days = (asOf - due) / 86_400_000;
  const channel = preview?.channel;
  const medium = channel?.medium ?? "";

  return (
    <dialog ref={dialog} className="overdue-details" aria-labelledby="overdue-heading" onClose={onClose}>
      <div className="invoice-toolbar">
        <h2 id="overdue-heading">Overdue details</h2>
        <button autoFocus aria-label="Close overdue details" onClick={() => dialog.current?.close()}><X size={18} /></button>
      </div>
      <div className="overdue-body">
        <p>{invoice.name} · {invoice.id}</p>
        <dl>
          <dt>Original due date</dt><dd><time dateTime={invoice.due}>{fullDate.format(due)}</time></dd>
          <dt>Time overdue</dt><dd>{days > 0 ? `${days} ${days === 1 ? "day" : "days"} overdue`
            : days === 0 ? "Due today (not paid at purchase)" : `Not due yet (due ${fullDate.format(due)})`}</dd>
        </dl>
        <small>As of {fullDate.format(asOf)}</small>
        {sms && <section className="sms-panel">
          <h3><MessageSquare size={17}/> {medium ? `${medium} reminder` : "Reminder"}</h3>
          {error && <p className="error" role="alert">{error}</p>}
          {!preview && !error && <p role="status">Loading reminder…</p>}
          {preview && !preview.eligible && <p>This invoice no longer has an overdue balance.</p>}
          {preview?.eligible && !flow && <form onSubmit={submit}>
            <p className="sms-text">{preview.text}</p>
            {preview.channel.address && <label>{preview.channel.address}
              <input type="tel" required readOnly={!!preview.phone} autoComplete="off" maxLength={35}
                value={phone} placeholder="+91…" onChange={e => setPhone(e.target.value)} />
            </label>}
            {!preview.channel.live && <small>Demo mode simulates the {medium}. Nobody is contacted.</small>}
            <button className="primary" disabled={busy}>
              {busy ? "Preparing…" : !owner ? `Draft ${medium} for owner`
                : preview.channel.live ? `Send ${medium}` : `Simulate ${medium}`}
            </button>
          </form>}
          {flow && <div role="status">
            <p>{flow.status === "running" ? "Submitting reminder…" :
              flow.status === "review" ? (owner ? "Details changed. Review the updated reminder before sending." : "Draft saved for owner approval.") :
              flow.actions.sms?.status === "skipped" ? "Skipped because the invoice is no longer overdue." :
              flow.actions.sms?.receipt ? (channel?.live ? `${medium} accepted by ${channel.provider}.` : `${medium} simulated.`) :
              flow.actions.sms?.error || "Open the details to see whether it was sent."}</p>
            {flow.actions.sms?.receipt && <small>Reference {flow.actions.sms.receipt.id}</small>}
            <button className="link" onClick={() => onReview(flow)}>Open details</button>
          </div>}
        </section>}
      </div>
    </dialog>
  );
}

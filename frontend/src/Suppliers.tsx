import { useEffect, useState } from "react";
import { api, inr, type AvailabilityResult, type Offer } from "./api";

export function SupplierQuotes({
  sku,
  admin,
  colSpan,
  onChanged,
}: {
  sku: string;
  /** Only the platform admin can switch a supplier's offer on or off. */
  admin: boolean;
  colSpan: number;
  onChanged: (notice: string) => void;
}) {
  const [offers, setOffers] = useState<Offer[] | null>(null),
    [busy, setBusy] = useState(""),
    [err, setErr] = useState("");

  useEffect(() => {
    let live = true;
    api<Offer[]>("offers?sku=" + encodeURIComponent(sku))
      .then((rows) => live && setOffers(rows))
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
  }, [sku]);

  async function toggle(o: Offer) {
    setBusy(o.id);
    setErr("");
    try {
      const r = await api<AvailabilityResult>(
        "offers/" + encodeURIComponent(o.id) + "/availability",
        "POST",
        { active: !o.active },
      );
      setOffers((rows) => rows && rows.map((x) => (x.id === o.id ? r.offer : x)));
      const n = r.affected.length;
      onChanged(
        `${o.supplier} marked ${r.offer.active ? "available" : "unavailable"}.` +
          (n ? ` ${n} plan${n === 1 ? "" : "s"} re-ranked for review.` : ""),
      );
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  }

  return (
    <tr className="supplier-row">
      <td colSpan={colSpan}>
        {err && <p className="supplier-error" role="alert">{err}</p>}
        {!offers ? (
          !err && <p className="muted">Loading quotes…</p>
        ) : (
          <table className="supplier-quotes" aria-label={"Supplier quotes for " + sku}>
            <thead>
              <tr>
                <th>Supplier</th>
                <th>Unit price</th>
                <th>Lead time</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {offers.map((o) => (
                <tr key={o.id}>
                  <td>{o.supplier}</td>
                  <td>{inr(o.unit_paise)}</td>
                  <td>{o.lead_days} day{o.lead_days === 1 ? "" : "s"}</td>
                  <td>
                    <span className={"badge " + (o.active ? "completed" : "failed")}>
                      {o.active ? "Active" : "Unavailable"}
                    </span>
                  </td>
                  <td>
                    {admin && (
                      <button
                        className="link supplier-toggle"
                        disabled={busy !== ""}
                        aria-label={
                          "Mark " + o.supplier + (o.active ? " unavailable" : " available")
                        }
                        onClick={() => toggle(o)}
                      >
                        {o.active ? "Mark unavailable" : "Mark available"}
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </td>
    </tr>
  );
}

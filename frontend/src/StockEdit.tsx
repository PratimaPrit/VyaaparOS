import { useState } from "react";
import { api, type Stock } from "./api";

// Loose stock is counted in grams for "kg" items and millilitres for "L" items.
const smallUnit = (looseUnit?: string) => (looseUnit === "L" ? "ml" : "g");
const toPaise = (rupees: FormDataEntryValue | null) => Math.round(Number(rupees) * 100);
const count = (v: FormData, key: string) => Number(v.get(key));
const text = (v: FormData, key: string) => String(v.get(key) ?? "").trim();

/** Admin-only editor shown under an inventory row: sends `PUT /api/stock/{sku}`. */
export function StockEditor({
  row,
  colSpan,
  onSaved,
  onCancel,
}: {
  row: Stock;
  colSpan: number;
  onSaved: (row: Stock) => void;
  onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false),
    [err, setErr] = useState("");
  async function save(v: FormData) {
    const body: Partial<Stock> = {
      name: text(v, "name"),
      pack: text(v, "pack"),
      stock: count(v, "stock"),
      threshold: count(v, "threshold"),
    };
    if (text(v, "price")) body.price = toPaise(v.get("price"));
    if (row.pack_size) body.loose = count(v, "loose");
    setBusy(true);
    setErr("");
    try {
      onSaved(await api<Stock>("stock/" + encodeURIComponent(row.id), "PUT", body));
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <tr className="stock-edit-row">
      <td colSpan={colSpan}>
        <form
          className="stock-form"
          aria-label={"Edit " + row.name + " " + row.pack}
          onSubmit={(e) => {
            e.preventDefault();
            void save(new FormData(e.currentTarget));
          }}
        >
          <label>
            Name
            <input name="name" required maxLength={60} defaultValue={row.name} />
          </label>
          <label>
            Pack
            <input name="pack" required maxLength={60} defaultValue={row.pack} />
          </label>
          <label>
            Sealed packs in stock
            <input name="stock" type="number" required min={0} step={1} defaultValue={row.stock} />
          </label>
          {row.pack_size ? (
            <label>
              Open pack ({smallUnit(row.loose_unit)})
              <input
                name="loose"
                type="number"
                required
                min={0}
                max={row.pack_size - 1}
                step={1}
                defaultValue={row.loose ?? 0}
              />
            </label>
          ) : null}
          <label>
            Reorder level
            <input name="threshold" type="number" required min={0} step={1} defaultValue={row.threshold} />
          </label>
          <label>
            Selling price (₹)
            <input
              name="price"
              type="number"
              required={row.price !== undefined}
              min={0}
              step={0.01}
              defaultValue={row.price === undefined ? "" : (row.price / 100).toFixed(2)}
            />
          </label>
          {err && (
            <p className="supplier-error" role="alert">
              {err}
            </p>
          )}
          <div className="stock-form-actions">
            <button type="button" disabled={busy} onClick={onCancel}>
              Cancel
            </button>
            <button className="primary" disabled={busy}>
              {busy ? "Saving…" : "Save"}
            </button>
          </div>
        </form>
      </td>
    </tr>
  );
}

/** Admin-only form for a new stock row: sends `POST /api/stock`. */
export function AddItem({
  onAdded,
  onCancel,
}: {
  onAdded: (row: Stock) => void;
  onCancel: () => void;
}) {
  const [busy, setBusy] = useState(false),
    [err, setErr] = useState(""),
    [looseUnit, setLooseUnit] = useState("");
  async function add(v: FormData) {
    const body: Stock = {
      id: text(v, "id"),
      name: text(v, "name"),
      pack: text(v, "pack"),
      stock: count(v, "stock"),
      threshold: count(v, "threshold"),
      price: toPaise(v.get("price")),
    };
    if (looseUnit) {
      body.loose_unit = looseUnit;
      body.pack_size = count(v, "pack_size");
    }
    setBusy(true);
    setErr("");
    try {
      onAdded(await api<Stock>("stock", "POST", body));
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <form
      className="stock-form add-item"
      aria-label="Add item"
      onSubmit={(e) => {
        e.preventDefault();
        void add(new FormData(e.currentTarget));
      }}
    >
      <label>
        Item ID
        <input
          name="id"
          required
          pattern="[a-z0-9\-]{1,60}"
          title="Lowercase letters, digits and dashes, e.g. tea-250g"
          placeholder="tea-250g"
          spellCheck={false}
        />
      </label>
      <label>
        Name
        <input name="name" required maxLength={60} placeholder="Tea" />
      </label>
      <label>
        Pack
        <input name="pack" required maxLength={60} placeholder="250 g packet" />
      </label>
      <label>
        Sealed packs in stock
        <input name="stock" type="number" required min={0} step={1} defaultValue={0} />
      </label>
      <label>
        Reorder level
        <input name="threshold" type="number" required min={0} step={1} defaultValue={0} />
      </label>
      <label>
        Selling price (₹)
        <input name="price" type="number" required min={0} step={0.01} />
      </label>
      <label>
        Sold loose
        <select value={looseUnit} onChange={(e) => setLooseUnit(e.target.value)}>
          <option value="">No</option>
          <option value="kg">By the kg</option>
          <option value="L">By the litre</option>
        </select>
      </label>
      {looseUnit && (
        <label>
          Pack size ({smallUnit(looseUnit)})
          <input name="pack_size" type="number" required min={1} step={1} placeholder="5000" />
        </label>
      )}
      {err && (
        <p className="supplier-error" role="alert">
          {err}
        </p>
      )}
      <div className="stock-form-actions">
        <button type="button" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button className="primary" disabled={busy}>
          {busy ? "Adding…" : "Add item"}
        </button>
      </div>
    </form>
  );
}

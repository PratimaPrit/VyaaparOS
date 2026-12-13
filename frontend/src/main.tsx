import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowRight,
  Boxes,
  ChevronDown,
  ChevronRight,
  CircleDollarSign,
  ClipboardList,
  GitBranch,
  LayoutDashboard,
  ListChecks,
  Menu,
  MessageCircle,
  Mic,
  Plus,
  Search,
  ShoppingBag,
  Store,
  Workflow as Route,
  X,
} from "lucide-react";
import {
  api,
  Config,
  Data,
  dateLabel,
  demo,
  Flow,
  type FlowSummary,
  initAuth,
  inr,
  type Invoice,
  login,
} from "./api";
import { Badge, Workflow } from "./Workflow";
import { Voice } from "./Voice";
import { InvoicePreview } from "./InvoicePreview";
import { OverdueDetails } from "./OverdueDetails";
import "./styles.css";
type View = "Overview" | "Workflows" | "Inventory" | "Receivables";
const tabs = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Workflows", icon: GitBranch },
  { name: "Inventory", icon: Boxes },
  { name: "Receivables", icon: CircleDollarSign },
] as const;
const sample =
  "Order 50 rice packets by tomorrow under ₹10,000 and remind customers with overdue payments.";
function App() {
  const [cfg, setCfg] = useState<Config>(),
    [data, setData] = useState<Data>(),
    [needLogin, setNeedLogin] = useState(false),
    [err, setErr] = useState(""),
    [view, setView] = useState<View>("Overview"),
    [invoiceId, setInvoiceId] = useState<string | null>(null),
    [overdueInvoice, setOverdueInvoice] = useState<Invoice | null>(null),
    [selected, select] = useState<string | null>(null),
    [detail, setDetail] = useState<Flow | null>(null),
    [composer, compose] = useState(false),
    [goal, setGoal] = useState(""),
    [busy, setBusy] = useState(false),
    [lang, setLang] = useState("en-IN"),
    [session, showSession] = useState(false),
    [mobile, setMobile] = useState(false),
    [search, filter] = useState(""),
    [formErr, setFormErr] = useState("");
  const initial = useRef(false);
  const refreshVersion = useRef(0);
  async function refresh() {
    const version = ++refreshVersion.current;
    const overview = view !== "Receivables" && view !== "Workflows";
    const fresh = await api<Data>("dashboard?summary=true&overview=" + overview);
    if (version === refreshVersion.current) setData(fresh);
    return fresh;
  }
  useEffect(() => {
    if (view === "Receivables" || view === "Workflows") {
      void refresh().catch(e => setErr(e.message));
    }
  }, [view]);
  useEffect(() => {
    if (initial.current) return;
    initial.current = true;
    (async () => {
      const c = await api<Config>("config");
      setCfg(c);
      if (await initAuth(c)) {
        try {
          await refresh();
        } catch (e) {
          if (c.auth !== "demo") throw e;
          await demo();
          await refresh();
        }
      } else setNeedLogin(true);
    })().catch((e) => setErr(e.message));
  }, []);
  useEffect(() => {
    if (!selected) return;
    let closed = false;
    let timer: ReturnType<typeof setTimeout>;
    async function loadDetail() {
      try {
        const flow = await api<Flow>("flows/" + selected);
        if (closed) return;
        setDetail(flow);
        if (flow.status === "running") timer = setTimeout(loadDetail, 650);
      } catch (e) {
        if (!closed) setErr((e as Error).message);
      }
    }
    void loadDetail();
    return () => { closed = true; clearTimeout(timer); };
  }, [selected, data?.user.shop, detail?.status === "running"]);
  useEffect(() => {
    if (!data?.flows.some((f) => f.status === "running")) return;
    const id = setInterval(
      () => refresh().catch((e) => setErr(e.message)),
      750,
    );
    return () => clearInterval(id);
  }, [data]);
  function nav(v: View) {
    setView(v);
    select(null);
    setDetail(null);
    filter("");
    setMobile(false);
    showSession(false);
  }
  function newFlow(text = "") {
    setGoal(text);
    setFormErr("");
    compose(true);
    setMobile(false);
  }
  function open(f: FlowSummary) {
    select(f.id);
    setView("Workflows");
    setMobile(false);
    filter("");
  }
  async function save() {
    setBusy(true);
    setFormErr("");
    try {
      const f = await api<Flow>("flows", "POST", { goal });
      await refresh();
      compose(false);
      open(f);
    } catch (e) {
      setFormErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const selectedFlow = detail?.id === selected ? detail : null;
  function changed(f: Flow) {
    setDetail(f);
    setData(
      (d) => d && { ...d, flows: d.flows.map((x) => (x.id === f.id ? f : x)) },
    );
    void refresh().catch((e) => setErr(e.message));
  }
  if (!data)
    return (
      <main className="startup">
        <img src="/mark.svg" width="52" />
        <h1>VyapaarOS</h1>
        {err ? (
          <>
            <p role="alert">{err}</p>
            <button onClick={() => location.reload()}>Retry</button>
          </>
        ) : needLogin ? (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const values = new FormData(e.currentTarget);
              try {
                await login(
                  String(values.get("email")),
                  String(values.get("password")),
                );
                await refresh();
              } catch (x) {
                setFormErr((x as Error).message);
              }
            }}
          >
            <h2>Sign in to your shop</h2>
            <label>
              Email
              <input name="email" type="email" required />
            </label>
            <label>
              Password
              <input name="password" type="password" required />
            </label>
            <button className="primary">Sign in</button>
            {formErr}
          </form>
        ) : (
          <p>Opening workspace…</p>
        )}
      </main>
    );
  const low = data.stock.filter((i) => i.stock < i.threshold);
  const awaiting = data.flows.filter((f) => f.status === "review").length;
  async function restock(sku: string) {
    setBusy(true);
    try {
      const flow = await api<Flow>("stock/" + encodeURIComponent(sku) + "/restock", "POST");
      setDetail(flow);
      open(flow);
      await refresh();
    } catch (e) { setErr((e as Error).message); }
    finally { setBusy(false); }
  }
  function flows(list: FlowSummary[]) {
    return list.length ? (
      <div className="flow-list">
        {list.map((f) => (
          <button className="flow-row" key={f.id} onClick={() => open(f)}>
            <span className="tile-icon">
              <Route size={18} />
            </span>
            <span>
              <strong>{f.goal}</strong>
              <small>
                {dateLabel(f.created)} · Revision {f.version}
              </small>
            </span>
            <Badge status={f.status} />
            <ChevronRight size={16} />
          </button>
        ))}
      </div>
    ) : (
      <div className="empty">
        <ClipboardList size={26} />
        <p>{search ? "No matching workflows" : "No workflows yet"}</p>
        {!search && (
          <button className="link" onClick={() => newFlow()}>
            Create your first workflow <ArrowRight size={14} />
          </button>
        )}
      </div>
    );
  }
  return (
    <div className="app">
      {mobile && (
        <button
          className="shade"
          aria-label="Close navigation"
          onClick={() => setMobile(false)}
        />
      )}
      <aside className={mobile ? "open" : ""}>
        <div className="brand">
          <img src="/mark.svg" />
          <span>
            Vyapaar<b>OS</b>
          </span>
        </div>
        <div className="navlabel">Workspace</div>
        <nav>
          {tabs.map((t) => (
            <button
              className={view === t.name ? "current" : ""}
              key={t.name}
              onClick={() => nav(t.name)}
            >
              <t.icon size={19} />
              {t.name}
              {t.name === "Workflows" && awaiting > 0 && <i>{awaiting}</i>}
            </button>
          ))}
        </nav>
        <div className="side-bottom">
          <div className="shopicon">
            <Store size={19} />
          </div>
          <div>
            <strong>{data.shop}</strong>
            <small>
              {data.user.role === "owner" ? "Shop owner" : "Shop staff"}
            </small>
          </div>
        </div>
      </aside>
      <main>
        <header>
          <div>
            <button
              className="mobile-toggle"
              aria-label="Open navigation"
              onClick={() => setMobile(true)}
            >
              <Menu />
            </button>
            <span className="muted">Workspace</span>
            <ChevronRight size={14} />
            <strong>{view}</strong>
          </div>
          <div className="account-wrap">
            <button className="account" onClick={() => showSession(!session)}>
              <span className="avatar">
                {data.shop
                  .split(" ")
                  .slice(0, 2)
                  .map((s) => s[0])
                  .join("")}
              </span>
              <span>{data.shop}</span>
              <ChevronDown size={14} />
            </button>
            {session && (
              <section className="session">
                <strong>
                  {cfg?.auth === "demo" ? "Demo session" : "Shop account"}
                </strong>
                <small>
                  {data.user.role} · {data.user.shop}
                </small>
                {cfg?.auth === "firebase" && (
                  <button
                    onClick={async () => {
                      const { getAuth, signOut } =
                        await import("firebase/auth");
                      await signOut(getAuth());
                      location.reload();
                    }}
                  >
                    Sign out
                  </button>
                )}
                {cfg?.auth === "demo" && (
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      const fd = new FormData(e.currentTarget);
                      try {
                        await demo(
                          String(fd.get("shop")),
                          String(fd.get("role")),
                        );
                        await refresh();
                        nav("Overview");
                      } catch (x) {
                        setErr((x as Error).message);
                      }
                    }}
                  >
                    <label>
                      Shop
                      <select name="shop" defaultValue={data.user.shop}>
                        <option value="sharma">Sharma Kirana Store</option>
                        <option value="mehta">Mehta Wholesale</option>
                      </select>
                    </label>
                    <label>
                      Role
                      <select name="role" defaultValue={data.user.role}>
                        <option>owner</option>
                        <option>staff</option>
                      </select>
                    </label>
                    <button>Switch session</button>
                  </form>
                )}
              </section>
            )}
          </div>
        </header>
        <div className="content">
          {err && (
            <div className="error" role="alert">
              {err}
              <button onClick={() => setErr("")}>Dismiss</button>
            </div>
          )}
          {selectedFlow ? (
            <Workflow
              key={selectedFlow.id}
              flow={selectedFlow}
              data={data}
              onBack={() => nav("Workflows")}
              onChange={changed}
            />
          ) : (
            <>
              <div className="heading-row">
                <div>
                  <div className="eyebrow">
                    {new Date(data.today + "T12:00:00").toLocaleDateString(
                      "en-IN",
                      {
                        weekday: "long",
                        day: "numeric",
                        month: "long",
                        year: "numeric",
                      },
                    )}
                  </div>
                  <h1>{view === "Overview" ? "Workspace overview" : view}</h1>
                </div>
                <button className="primary" onClick={() => newFlow()}>
                  <Plus size={17} /> New workflow
                </button>
              </div>
              {view === "Overview" ? (
                <>
                  <section className="hero">
                    <div>
                      <div className="voice-label">
                        <span className="sound">▂▅▇▃</span> Voice assistant
                      </div>
                      <h2>
                        What needs doing
                        <br />
                        in your shop?
                      </h2>
                      <p>Plan a purchase or follow up on payments.</p>
                      <button onClick={() => newFlow()}>
                        <Mic size={16} /> Start a request{" "}
                        <ArrowRight size={15} />
                      </button>
                    </div>
                    <div className="hero-art" aria-hidden="true">
                      <div className="orbit o1" />
                      <div className="orbit o2" />
                      <div className="orbit o3" />
                      <div className="wave">
                        {Array.from({ length: 33 }, (_, i) => (
                          <i
                            key={i}
                            style={{
                              height: [
                                8, 12, 20, 15, 30, 46, 34, 26, 52, 72, 44, 32,
                                58, 88, 62, 44, 78, 105, 68, 42, 58, 80, 49, 34,
                                54, 38, 24, 30, 19, 14, 22, 12, 8,
                              ][i],
                            }}
                          />
                        ))}
                      </div>
                    </div>
                  </section>
                  <section className="metrics">
                    {[
                      {
                        title: "Inventory items",
                        value: data.stock.length,
                        note: low.length + " below reorder level",
                        icon: Boxes,
                        view: "Inventory",
                      },
                      {
                        title: "Overdue balance",
                        value: inr(data.overdue.balance),
                        note: data.overdue.count + " open invoices",
                        icon: CircleDollarSign,
                        view: "Receivables",
                      },
                      {
                        title: "Awaiting approval",
                        value: awaiting,
                        note: "Workflows ready for review",
                        icon: ListChecks,
                        view: "Workflows",
                      },
                    ].map((x) => (
                      <button key={x.title} onClick={() => nav(x.view as View)}>
                        <div>
                          <span className="metric-icon">
                            <x.icon size={18} />
                          </span>
                          <span>{x.title}</span>
                        </div>
                        <b>{x.value}</b>
                        <small>{x.note}</small>
                      </button>
                    ))}
                  </section>
                  <div className="lower">
                    <section className="panel">
                      <div className="section-title">
                        <h2>Recent workflows</h2>
                        <button
                          className="link"
                          onClick={() => nav("Workflows")}
                        >
                          View all <ArrowRight size={14} />
                        </button>
                      </div>
                      {flows(data.flows.slice(0, 4))}
                    </section>
                    <section className="panel quick">
                      <h2>Quick requests</h2>
                      {[
                        {
                          icon: ShoppingBag,
                          name: "Replenish rice stock",
                          sub: "Compare supplier quotes",
                          text: "Order 50 rice packets by tomorrow under ₹10,000",
                        },
                        {
                          icon: MessageCircle,
                          name: "Collect overdue dues",
                          sub: "Draft customer reminders",
                          text: "Remind customers with overdue payments",
                        },
                        {
                          icon: Route,
                          name: "Order and send reminders",
                          sub: "Run the combined workflow",
                          text: sample,
                        },
                      ].map((x) => (
                        <button key={x.name} onClick={() => newFlow(x.text)}>
                          <span className="tile-icon">
                            <x.icon size={17} />
                          </span>
                          <span>
                            <strong>{x.name}</strong>
                            <small>{x.sub}</small>
                          </span>
                          <ChevronRight size={15} />
                        </button>
                      ))}
                    </section>
                  </div>
                </>
              ) : (
                <section className="panel">
                  <div className="section-title">
                    <h2>
                      {view === "Inventory"
                        ? "Stock on hand"
                        : view === "Receivables"
                          ? "Customer invoices"
                          : "All workflows"}
                    </h2>
                    <label className="search">
                      <Search size={16} />
                      <input
                        aria-label={"Search " + view}
                        placeholder="Search"
                        value={search}
                        onChange={(e) => filter(e.target.value)}
                      />
                    </label>
                  </div>
                  {view === "Workflows" ? (
                    flows(
                      data.flows.filter((f) =>
                        (f.goal + " " + f.status)
                          .toLowerCase()
                          .includes(search.toLowerCase()),
                      ),
                    )
                  ) : (
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            {(view === "Inventory"
                              ? [
                                  "Item",
                                  "Pack size",
                                  "Available",
                                  "Reorder level",
                                  "Status",
                                ]
                              : [
                                  "Customer",
                                  "Invoice",
                                  "Due date",
                                  "Balance",
                                  "Status",
                                ]
                            ).map((s) => (
                              <th key={s}>{s}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {view === "Inventory"
                            ? data.stock
                                .filter((s) =>
                                  (s.name + s.pack)
                                    .toLowerCase()
                                    .includes(search.toLowerCase()),
                                )
                                .map((s) => (
                                  <tr key={s.id}>
                                    <td>
                                      <strong>{s.name}</strong>
                                    </td>
                                    <td>{s.pack}</td>
                                    <td>{s.stock}</td>
                                    <td>{s.threshold}</td>
                                    <td>
                                      <span
                                        className={
                                          "badge " +
                                          (s.stock < s.threshold
                                            ? "review"
                                            : "completed")
                                        }
                                      >
                                        {s.stock < s.threshold
                                          ? "Low stock"
                                          : "In stock"}
                                      </span>
                                      {s.stock < s.threshold && <button className="link restock" disabled={busy}
                                        aria-label={"Restock " + s.name + " " + s.pack}
                                        onClick={() => restock(s.id)}>Restock</button>}
                                    </td>
                                  </tr>
                                ))
                            : data.invoices
                                .filter((i) =>
                                  (i.name + i.id)
                                    .toLowerCase()
                                    .includes(search.toLowerCase()),
                                )
                                .map((i) => (
                                  <tr key={i.id}>
                                    <td>
                                      <strong>{i.name}</strong>
                                    </td>
                                    <td>
                                      <button
                                        className="invoice-number"
                                        aria-label={"View invoice " + i.id}
                                        onClick={() => setInvoiceId(i.id)}
                                      >
                                        {i.id}
                                      </button>
                                    </td>
                                    <td>{dateLabel(i.due)}</td>
                                    <td>{inr(i.balance)}</td>
                                    <td>
                                      {i.balance > 0 && i.due < data.today ? (
                                        <button className="badge review overdue-button"
                                          aria-label={"Overdue details for " + i.id}
                                          aria-haspopup="dialog"
                                          onClick={() => setOverdueInvoice(i)}>
                                          Overdue
                                        </button>
                                      ) : (
                                        <span className="badge">{i.balance <= 0 ? "Settled" : "Open"}</span>
                                      )}
                                    </td>
                                  </tr>
                                ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </main>
      {invoiceId && (
        <InvoicePreview
          key={invoiceId}
          id={invoiceId}
          onClose={() => setInvoiceId(null)}
        />
      )}
      {overdueInvoice && (
        <OverdueDetails invoice={overdueInvoice} today={data.today} owner={data.user.role === "owner"}
          onSaved={() => {void refresh().catch(e => setErr(e.message));}}
          onReview={f => {setOverdueInvoice(null); setDetail(f); open(f);}}
          onClose={() => setOverdueInvoice(null)} />
      )}
      {composer && (
        <div
          className="overlay"
          onKeyDown={(e) => {
            if (e.key === "Escape" && !busy) compose(false);
          }}
        >
          <section
            className="dialog"
            role="dialog"
            aria-modal="true"
            aria-label="New workflow"
          >
            <div className="section-title">
              <h2>New workflow</h2>
              <button
                aria-label="Close"
                disabled={busy}
                onClick={() => compose(false)}
              >
                <X size={18} />
              </button>
            </div>
            <p>
              Speak or type a request. You can review every action before
              approval.
            </p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                void save();
              }}
            >
              <label>
                Your request
                <textarea
                  autoFocus
                  required
                  maxLength={2500}
                  rows={4}
                  value={goal}
                  placeholder="Order 50 rice packets by tomorrow under ₹10,000…"
                  onChange={(e) => setGoal(e.target.value)}
                />
              </label>
              <div className="voice-tools">
                <Voice
                  live={!!cfg?.live}
                  lang={lang}
                  onText={(s) =>
                    setGoal((g) => (g + " " + s).trim().slice(0, 2500))
                  }
                  onError={setFormErr}
                />
                {!cfg?.live && (
                  <select
                    aria-label="Speech language"
                    value={lang}
                    onChange={(e) => setLang(e.target.value)}
                  >
                    <option value="en-IN">English</option>
                    <option value="hi-IN">Hindi / Hinglish</option>
                  </select>
                )}
              </div>
              <button
                type="button"
                className="link"
                onClick={() => setGoal(sample)}
              >
                Use example request
              </button>
              {formErr && (
                <p role="alert" className="error">
                  {formErr}
                </p>
              )}
              <div className="actions">
                <button className="primary" disabled={!goal.trim() || busy}>
                  {busy ? "Preparing plan…" : "Prepare plan"}{" "}
                  <ArrowRight size={16} />
                </button>
              </div>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
if (import.meta.env.PROD && "serviceWorker" in navigator)
  navigator.serviceWorker.register("/sw.js").catch(() => {});

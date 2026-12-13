import { Fragment, useEffect, useRef, useState } from "react";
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
  ReceiptText,
  Search,
  ShieldCheck,
  Users,
  ShoppingBag,
  Store,
  Workflow as Route,
  X,
} from "lucide-react";
import {
  api,
  ApiError,
  canApprove,
  chooseMerchant,
  Config,
  Data,
  dateLabel,
  demo,
  emailLink,
  Flow,
  type FlowSummary,
  initAuth,
  inr,
  type Invoice,
  logout,
  type Me,
  measure,
  merchant,
  type Role,
  roleLabel,
  type Stock,
} from "./api";
import { forgetSignup, type Gate, SignIn } from "./SignIn";
import { Badge, Workflow } from "./Workflow";
import { type Turn, Voice } from "./Voice";
import { InvoicePreview } from "./InvoicePreview";
import { OverdueDetails } from "./OverdueDetails";
import { SupplierQuotes } from "./Suppliers";
import { Billing } from "./Billing";
import { Paged } from "./Paged";
import { AdminPanel, MerchantSwitcher, Team } from "./Admin";
import { AddItem, StockEditor } from "./StockEdit";
import "./styles.css";
type View = "Overview" | "Workflows" | "Inventory" | "Billing" | "Team" | "Admin";
const tabs = [
  { name: "Overview", label: "Overview", icon: LayoutDashboard },
  { name: "Workflows", label: "Orders", icon: GitBranch },
  { name: "Inventory", label: "Inventory", icon: Boxes },
  { name: "Billing", label: "Billing", icon: ReceiptText },
  { name: "Team", label: "Team", icon: Users },
  { name: "Admin", label: "Admin", icon: ShieldCheck },
] as const;
const label = (v: View) => tabs.find((t) => t.name === v)!.label;
const sample =
  "Order 50 rice packets by tomorrow and remind customers with overdue payments.";
const status = (e: unknown, code: number): e is ApiError =>
  e instanceof ApiError && e.status === code;
function App() {
  const [cfg, setCfg] = useState<Config>(),
    [data, setData] = useState<Data>(),
    [me, setMe] = useState<Me & { role: Role }>(),
    // Set while a sign-in screen is needed (Firebase mode); null once the workspace can open.
    [gate, setGate] = useState<Gate | null>(null),
    [err, setErr] = useState(""),
    [view, setView] = useState<View>("Overview"),
    [invoiceId, setInvoiceId] = useState<string | null>(null),
    [overdueInvoice, setOverdueInvoice] = useState<Invoice | null>(null),
    [alertSms, setAlertSms] = useState(false),
    [selected, select] = useState<string | null>(null),
    [detail, setDetail] = useState<Flow | null>(null),
    [composer, compose] = useState(false),
    [goal, setGoal] = useState(""),
    [busy, setBusy] = useState(false),
    [lang, setLang] = useState("en-IN"),
    [session, showSession] = useState(false),
    [mobile, setMobile] = useState(false),
    [search, filter] = useState(""),
    [formErr, setFormErr] = useState(""),
    [quotesFor, showQuotes] = useState<string | null>(null),
    [editing, setEditing] = useState<string | null>(null),
    [adding, setAdding] = useState(false),
    [demoRole, setDemoRole] = useState(""),
    [stockNotice, setStockNotice] = useState("");
  const [voiceTurns, setVoiceTurns] = useState<Turn[]>([]);
  // True once `data` came from a `billing=true` response (rows carry items and dates).
  const [billingLoaded, setBillingLoaded] = useState(false);
  const initial = useRef(false);
  const refreshVersion = useRef(0);
  // Refs so listeners and in-flight callbacks see the latest view and auth mode.
  const viewRef = useRef<View>("Overview");
  const authRef = useRef("");
  const ready = useRef(false);
  const accountRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLDialogElement>(null);
  async function refresh(v = viewRef.current) {
    const version = ++refreshVersion.current;
    const overview = v !== "Workflows" && v !== "Billing";
    const fresh = await api<Data>(
      "dashboard?summary=true&overview=" + overview + (v === "Billing" ? "&billing=true" : ""),
    );
    if (version === refreshVersion.current) {
      setData(fresh);
      setBillingLoaded(v === "Billing");
      ready.current = true;
    }
    return fresh;
  }
  /** Cloud sessions that the API no longer accepts go back to the login screen. */
  function fail(e: unknown) {
    if (authRef.current === "firebase" && status(e, 401)) {
      ready.current = false;
      void logout().catch(() => {}).finally(() => {
        setData(undefined);
        setMe(undefined);
        setErr("");
        setGate({ kind: "login", error: e.message });
      });
      return;
    }
    setErr((e as Error).message);
  }
  /**
   * Signing in: a 403 from `/api/me` is either a password sign-in without two-step
   * verification (enroll a mobile) or no access (shown with a sign-out button).
   */
  function failEntry(e: unknown) {
    if (authRef.current === "firebase" && status(e, 403))
      setGate(
        e.authRequired === "second-factor"
          ? { kind: "second-factor" }
          : { kind: "denied", message: e.message },
      );
    else fail(e);
  }
  /**
   * Reads who is signed in, then loads view `v`. An account without a shop goes to the
   * create-or-wait screen. An admin without a valid merchant gets the Admin view to pick one;
   * nobody else ever sends `X-Merchant-Id`.
   */
  async function loadSession(v = viewRef.current) {
    const m = await api<Me>("me");
    const role = m.role;
    if (role !== "admin" || !m.merchant) chooseMerchant("");
    if (!role) {
      setGate({ kind: "no-role", me: m });
      return;
    }
    if (m.email) forgetSignup(m.email);
    if (role === "admin" && !m.merchant) {
      ready.current = false;
      setData(undefined);
      viewRef.current = "Admin";
      setView("Admin");
    } else {
      if ((v === "Admin" && role !== "admin") || (v === "Team" && role !== "owner")) v = "Overview";
      viewRef.current = v;
      setView(v);
      await refresh(v);
    }
    setMe({ ...m, role });
    setGate(null);
  }
  /** Firebase sign-in finished: open the workspace, or show the step that is still missing. */
  async function openSession() {
    try {
      await loadSession("Overview");
    } catch (e) {
      failEntry(e);
    }
  }
  /** Admin: work in merchant `id`. Rejects with the API's message (404 for an unknown id). */
  async function switchMerchant(id: string) {
    const previous = merchant();
    chooseMerchant(id);
    let m: Me;
    try {
      [m] = await Promise.all([api<Me>("me"), refresh(viewRef.current)]);
    } catch (e) {
      chooseMerchant(previous);
      throw e;
    }
    clearView();
    setErr("");
    setMe((s) => s && { ...s, merchant: m.merchant });
  }
  useEffect(() => {
    const again = () => {
      if (ready.current && document.visibilityState === "visible")
        void refresh().catch(fail);
    };
    window.addEventListener("focus", again);
    document.addEventListener("visibilitychange", again);
    return () => {
      window.removeEventListener("focus", again);
      document.removeEventListener("visibilitychange", again);
    };
  }, []);
  useEffect(() => {
    if (!session) return;
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") showSession(false);
    };
    const down = (e: PointerEvent) => {
      if (!accountRef.current?.contains(e.target as Node)) showSession(false);
    };
    document.addEventListener("keydown", key);
    document.addEventListener("pointerdown", down);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("pointerdown", down);
    };
  }, [session]);
  useEffect(() => {
    if (!composer) return;
    const element = composerRef.current!;
    element.showModal();
    return () => element.close();
  }, [composer]);
  useEffect(() => {
    if (initial.current) return;
    initial.current = true;
    (async () => {
      const c = await api<Config>("config");
      authRef.current = c.auth;
      setCfg(c);
      const signedIn = await initAuth(c);
      // An emailed invite link signs in on its own, whoever was signed in before.
      const link = c.auth === "demo" ? null : await emailLink();
      if (link) setGate({ kind: "email-link", email: link.email });
      else if (signedIn) {
        try {
          await loadSession();
        } catch (e) {
          if (c.auth !== "demo") throw e;
          chooseMerchant("");
          await demo();
          await loadSession();
        }
      } else setGate({ kind: "login" });
    })().catch(failEntry);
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
  }, [selected, me?.merchant?.id, detail?.status === "running"]);
  useEffect(() => {
    if (!data?.flows.some((f) => f.status === "running")) return;
    const id = setInterval(() => refresh().catch(fail), 750);
    return () => clearInterval(id);
  }, [data]);
  function clearView() {
    select(null);
    setDetail(null);
    filter("");
    setMobile(false);
    showSession(false);
    setStockNotice("");
    showQuotes(null);
    setEditing(null);
    setAdding(false);
  }
  function nav(v: View) {
    viewRef.current = v;
    setView(v);
    clearView();
    // An admin without a merchant has no shop data to load.
    if (me?.role !== "admin" || me.merchant) void refresh(v).catch(fail);
  }
  async function signOut() {
    await logout();
    ready.current = false;
    setData(undefined);
    setMe(undefined);
    setErr("");
    setGate({ kind: "login" });
  }
  function newFlow(text = "") {
    setGoal(text);
    setFormErr("");
    compose(true);
    setMobile(false);
  }
  function open(f: FlowSummary) {
    select(f.id);
    viewRef.current = "Workflows";
    setView("Workflows");
    setMobile(false);
    void refresh("Workflows").catch(fail);
    filter("");
  }
  async function save() {
    setBusy(true);
    setFormErr("");
    let f: Flow;
    try {
      f = await api<Flow>("flows", "POST", { goal });
    } catch (e) {
      setFormErr((e as Error).message);
      return;
    } finally {
      setBusy(false);
    }
    // The flow exists now: close and clear the composer so a retry cannot create a second one.
    compose(false);
    setGoal("");
    setVoiceTurns([]);
    setDetail(f);
    open(f);
  }
  const selectedFlow = detail?.id === selected ? detail : null;
  function changed(f: Flow) {
    setDetail(f);
    setData(
      (d) => d && { ...d, flows: d.flows.map((x) => (x.id === f.id ? f : x)) },
    );
    void refresh().catch(fail);
  }
  if (!me)
    return (
      <main className={"startup" + (!err && gate ? " login" : "")}>
        <img src="/mark.svg" width="52" alt="" />
        <h1>
          Vyapaar<b>OS</b>
        </h1>
        {err ? (
          <>
            <p role="alert">{err}</p>
            <button onClick={() => location.reload()}>Retry</button>
            {cfg?.auth === "firebase" && <button onClick={() => void signOut()}>Sign out</button>}
          </>
        ) : gate ? (
          <SignIn gate={gate} onSignedIn={openSession} onSignOut={signOut} />
        ) : (
          <p>Opening workspace…</p>
        )}
      </main>
    );
  const admin = me.role === "admin";
  // An admin works in no merchant until one is picked; until then only the Admin view exists.
  const needMerchant = admin && !me.merchant;
  const owner = canApprove(me.role);
  const shopName = me.merchant?.name ?? "No merchant selected";
  /** Which views this role may open; the server enforces the same rules on every endpoint. */
  const allowed = (v: View) =>
    v === "Admin" ? admin : v === "Team" ? me.role === "owner" && !!me.merchant : !needMerchant;
  // Shown instead of a view the role cannot open (stale tab, role changed); its endpoints are never called.
  const notAllowed = (
    <section className="panel not-allowed" role="alert">
      <h2>Not allowed</h2>
      <p className="muted">A {roleLabel[me.role].toLowerCase()} cannot open this page.</p>
    </section>
  );
  const low = data ? data.stock.filter((i) => i.stock < i.threshold) : [];
  const awaiting = data ? data.flows.filter((f) => f.status === "review").length : 0;
  function stockSaved(row: Stock, verb: string) {
    setEditing(null);
    setAdding(false);
    setStockNotice(`${verb} ${row.name} ${row.pack}.`);
    void refresh().catch(fail);
  }
  async function restock(sku: string) {
    setBusy(true);
    try {
      const flow = await api<Flow>("stock/" + encodeURIComponent(sku) + "/restock", "POST");
      setDetail(flow);
      open(flow);
    } catch (e) { fail(e); }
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
        <p>{search ? "No matching orders" : "No orders yet"}</p>
        {!search && (
          <button className="link" onClick={() => newFlow()}>
            Place your first order <ArrowRight size={14} />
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
          {tabs.filter((t) => allowed(t.name)).map((t) => (
            <button
              className={view === t.name ? "current" : ""}
              aria-current={view === t.name ? "page" : undefined}
              key={t.name}
              onClick={() => nav(t.name)}
            >
              <t.icon size={19} />
              {t.label}
              {t.name === "Workflows" && awaiting > 0 && <i>{awaiting}</i>}
            </button>
          ))}
        </nav>
        <div className="side-bottom">
          <div className="shopicon">
            <Store size={19} />
          </div>
          <div className="side-merchant">
            <strong>{shopName}</strong>
            <small>{roleLabel[me.role]}</small>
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
            <strong>{label(view)}</strong>
          </div>
          {admin && <MerchantSwitcher current={me.merchant} onSwitch={switchMerchant} />}
          <div className="account-wrap" ref={accountRef}>
            <button
              className="account"
              aria-expanded={session}
              onClick={() => {
                setDemoRole("");
                showSession(!session);
              }}
            >
              <span className="avatar">
                {(me.merchant?.name ?? roleLabel[me.role])
                  .split(" ")
                  .slice(0, 2)
                  .map((s) => s[0])
                  .join("")}
              </span>
              <span>{me.merchant?.name ?? roleLabel[me.role]}</span>
              <ChevronDown size={14} />
            </button>
            {session && (
              <section className="session">
                <strong>
                  {cfg?.auth === "demo" ? "Demo session" : me.email || "Signed in"}
                </strong>
                <small>
                  {roleLabel[me.role]} · {shopName}
                </small>
                {cfg?.auth === "firebase" && (
                  <button onClick={() => void signOut()}>Sign out</button>
                )}
                {cfg?.auth === "demo" && (
                  <form
                    onSubmit={async (e) => {
                      e.preventDefault();
                      const fd = new FormData(e.currentTarget);
                      try {
                        chooseMerchant("");
                        await demo(
                          String(fd.get("shop") ?? "sharma"),
                          String(fd.get("role")),
                        );
                        clearView();
                        setDemoRole("");
                        await loadSession("Overview");
                      } catch (x) {
                        fail(x);
                      }
                    }}
                  >
                    {(demoRole || me.role) !== "admin" && (
                      <label>
                        Shop
                        <select name="shop" defaultValue={data?.user.shop ?? "sharma"}>
                          <option value="sharma">Sharma Kirana Store</option>
                          <option value="mehta">Mehta Wholesale</option>
                        </select>
                      </label>
                    )}
                    <label>
                      Role
                      <select
                        name="role"
                        value={demoRole || me.role}
                        onChange={(e) => setDemoRole(e.target.value)}
                      >
                        <option>owner</option>
                        <option>staff</option>
                        <option>admin</option>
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
          {err && !(view === "Billing" && !billingLoaded && !selectedFlow) && (
            <div className="error" role="alert">
              {err}
              <button onClick={() => setErr("")}>Dismiss</button>
            </div>
          )}
          {view === "Admin" ? (
            allowed("Admin") ? (
              <AdminPanel current={me.merchant} emails={cfg?.auth === "firebase"} onOpen={switchMerchant} />
            ) : (
              notAllowed
            )
          ) : view === "Team" ? (
            allowed("Team") && me.merchant ? (
              <>
                <div className="heading-row">
                  <div>
                    <div className="eyebrow">{me.merchant.name}</div>
                    <h1>Team</h1>
                  </div>
                </div>
                <Team key={me.merchant.id} merchant={me.merchant} admin={false} emails={cfg?.auth === "firebase"} />
              </>
            ) : (
              notAllowed
            )
          ) : !allowed(view) ? (
            notAllowed
          ) : !data ? (
            <p className="muted" role="status">Opening workspace…</p>
          ) : selectedFlow ? (
            <Workflow
              key={selectedFlow.id}
              flow={selectedFlow}
              data={data}
              channels={cfg?.channels ?? {}}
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
                  <h1>{view === "Overview" ? "Workspace overview" : label(view)}</h1>
                </div>
                {view !== "Billing" && (
                  <button className="primary" onClick={() => newFlow()}>
                    <Plus size={17} /> New order
                  </button>
                )}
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
                        note:
                          data.overdue.count +
                          (data.overdue.count === 1 ? " overdue invoice" : " overdue invoices"),
                        icon: CircleDollarSign,
                        view: "Billing",
                      },
                      {
                        title: "Awaiting approval",
                        value: awaiting,
                        note: "Waiting for your approval",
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
                        <h2>Recent orders</h2>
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
                          name: "Order rice stock",
                          sub: "Picks the cheapest supplier",
                          text: "Order 50 rice packets by tomorrow",
                        },
                        {
                          icon: MessageCircle,
                          name: "Collect udhaar",
                          sub: "Remind customers who owe you",
                          text: "Remind customers with overdue payments",
                        },
                        {
                          icon: Route,
                          name: "Order stock + collect udhaar",
                          sub: "Both in one go",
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
              ) : view === "Billing" ? (
                billingLoaded ? (
                  <Billing key={me.merchant?.id} data={data} onChanged={refresh} onView={setInvoiceId}
                    onAlert={i => {setAlertSms(true); setOverdueInvoice(i);}}
                    onDetails={i => {setAlertSms(false); setOverdueInvoice(i);}} />
                ) : err ? (
                  <div className="error" role="alert">
                    {err}
                    <button onClick={() => { setErr(""); void refresh("Billing").catch(fail); }}>Retry</button>
                  </div>
                ) : (
                  <p className="muted" role="status">Loading bills…</p>
                )
              ) : (
                <section className="panel">
                  <div className="section-title">
                    <h2>{view === "Inventory" ? "Stock on hand" : "All orders"}</h2>
                    {view === "Inventory" && admin && !adding && (
                      <button
                        className="add-item-toggle"
                        onClick={() => {
                          setStockNotice("");
                          setAdding(true);
                        }}
                      >
                        <Plus size={15} /> Add item
                      </button>
                    )}
                    <label className="search">
                      <Search size={16} />
                      <input
                        aria-label={"Search " + label(view)}
                        placeholder="Search"
                        value={search}
                        onChange={(e) => filter(e.target.value)}
                      />
                    </label>
                  </div>
                  {view === "Workflows" ? (
                    <Paged
                      items={data.flows.filter((f) =>
                        (f.goal + " " + f.status)
                          .toLowerCase()
                          .includes(search.toLowerCase()),
                      )}
                      reset={search}
                      label="Orders"
                    >
                      {flows}
                    </Paged>
                  ) : (
                    <>
                    {adding && (
                      <AddItem
                        onAdded={(row) => stockSaved(row, "Added")}
                        onCancel={() => setAdding(false)}
                      />
                    )}
                    <Paged
                      items={data.stock.filter((s) =>
                        (s.name + s.pack).toLowerCase().includes(search.toLowerCase()),
                      )}
                      reset={search}
                      label="Inventory"
                    >{(page) => (
                    <div className="table-scroll">
                      {stockNotice && (
                        <p className="supplier-notice" role="status">{stockNotice}</p>
                      )}
                      <table className="stack-table">
                        <thead>
                          <tr>
                            {["Item", "Pack size", "Available", "Reorder level", "Status"].map((s) => (
                              <th key={s}>{s}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {!data.stock.some((s) =>
                            (s.name + s.pack).toLowerCase().includes(search.toLowerCase()),
                          ) && (
                            <tr>
                              <td colSpan={5} className="muted">
                                {search ? "No items match your search." : "No items yet."}
                              </td>
                            </tr>
                          )}
                          {page.map((s) => (
                                  <Fragment key={s.id}>
                                  <tr>
                                    <td data-label="Item">
                                      <button
                                        className="link supplier-expand"
                                        aria-expanded={quotesFor === s.id}
                                        aria-label={"Supplier quotes for " + s.name + " " + s.pack}
                                        onClick={() => showQuotes(quotesFor === s.id ? null : s.id)}
                                      >
                                        {quotesFor === s.id ? "▾" : "▸"}
                                      </button>{" "}
                                      <strong>{s.name}</strong>
                                    </td>
                                    <td data-label="Pack size">{s.pack}</td>
                                    <td data-label="Available">
                                      {s.stock}
                                      {s.loose ? <small className="muted"> + {measure(s.loose, s.loose_unit)} open</small> : null}
                                    </td>
                                    <td data-label="Reorder level">{s.threshold}</td>
                                    <td data-label="Status">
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
                                      {owner && s.stock < s.threshold && <button className="link restock" disabled={busy}
                                        aria-label={"Restock " + s.name + " " + s.pack}
                                        onClick={() => restock(s.id)}>Restock</button>}
                                      {admin && <button className="link restock"
                                        aria-expanded={editing === s.id}
                                        aria-label={"Edit " + s.name + " " + s.pack}
                                        onClick={() => {
                                          setStockNotice("");
                                          setEditing(editing === s.id ? null : s.id);
                                        }}>Edit</button>}
                                    </td>
                                  </tr>
                                  {admin && editing === s.id && (
                                    <StockEditor
                                      row={s}
                                      colSpan={5}
                                      onSaved={(row) => stockSaved(row, "Saved")}
                                      onCancel={() => setEditing(null)}
                                    />
                                  )}
                                  {quotesFor === s.id && (
                                    <SupplierQuotes
                                      sku={s.id}
                                      admin={admin}
                                      colSpan={5}
                                      onChanged={(msg) => {
                                        setStockNotice(msg);
                                        void refresh().catch(fail);
                                      }}
                                    />
                                  )}
                                  </Fragment>
                                ))}
                        </tbody>
                      </table>
                    </div>
                    )}</Paged>
                    </>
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
          // A replaced dialog's late close event must not close its successor.
          onClose={() => setInvoiceId((c) => (c === invoiceId ? null : c))}
        />
      )}
      {overdueInvoice && data && (
        <OverdueDetails key={overdueInvoice.id} invoice={overdueInvoice} today={data.today}
          owner={owner} sms={alertSms}
          onSaved={() => {void refresh().catch(fail);}}
          onReview={f => {setOverdueInvoice(null); setDetail(f); open(f);}}
          onClose={() => setOverdueInvoice(c => (c?.id === overdueInvoice.id ? null : c))} />
      )}
      {composer && (
          <dialog
            ref={composerRef}
            className="dialog composer"
            aria-label="New order"
            onCancel={(e) => {
              e.preventDefault();
              if (!busy) compose(false);
            }}
          >
            <div className="section-title">
              <h2>New order</h2>
              <button
                aria-label="Close"
                disabled={busy}
                onClick={() => compose(false)}
              >
                <X size={18} />
              </button>
            </div>
            <p>Say or type what you need, how much, and by when.</p>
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
                  placeholder="Order 50 rice packets by tomorrow…"
                  onChange={(e) => setGoal(e.target.value)}
                />
              </label>
              <div className="voice-tools">
                <Voice
                  live={!!cfg?.live}
                  lang={lang}
                  onText={(s) =>
                    setGoal((g) =>
                      (g + s).replace(/\s+/g, " ").trimStart().slice(0, 2500),
                    )
                  }
                  onTurns={setVoiceTurns}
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
              {voiceTurns.length > 0 && (
                <ol className="voice-log" aria-label="Voice conversation" aria-live="polite">
                  {voiceTurns.map((t, i) => (
                    <li key={i} className={t.who}>
                      <span>{t.who === "you" ? "You" : "Assistant"}</span>
                      {t.text}
                    </li>
                  ))}
                </ol>
              )}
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
          </dialog>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
if (import.meta.env.PROD && "serviceWorker" in navigator)
  navigator.serviceWorker.register("/sw.js").catch(() => {});

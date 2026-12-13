export type Intent = {
  purchase: boolean;
  reminders: boolean;
  sku: string | null;
  quantity: number | null;
  mode: "buy" | "target";
  budget: number | null;
  deadline: string | null;
};
export type Payload = {
  qty?: number;
  sku?: string;
  total?: number;
  supplier?: string;
  eta?: string;
  expires?: string;
  name?: string;
  customer?: string;
  balance?: number;
  text?: string;
  phone?: string;
  channel?: "demo" | "twilio";
};
export type Action = {
  kind: "order" | "reminder";
  payload: Payload;
  status: string;
  attempts: number;
  receipt?: { id: string; status: string; provider?: string };
  error?: string;
};
export type Flow = {
  id: string;
  goal: string;
  created: string;
  version: number;
  status: string;
  intent: Intent;
  actions: Record<string, Action>;
  issues: string[];
  note: string;
  events: { message: string; at: string; actor: string }[];
  excluded: string[];
  messages: Record<string, string>;
  sms?: {invoice_id: string; phone: string; mode: "demo" | "twilio"};
};
export type FlowSummary = Pick<Flow, "id" | "goal" | "created" | "version" | "status">;
export type Stock = {
  id: string;
  name: string;
  pack: string;
  stock: number;
  threshold: number;
};
export type Invoice = {
  id: string;
  customer: string;
  name: string;
  due: string;
  balance: number;
};
export type Data = {
  shop: string;
  user: { shop: string; role: string; uid: string };
  stock: Stock[];
  invoices: Invoice[];
  overdue: {count: number; balance: number};
  flows: FlowSummary[];
  today: string;
};
export type Config = {
  auth: string;
  live: boolean;
  firebase: Record<string, string>;
};
export const inr = (n: number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 0,
    maximumFractionDigits: 2,
  }).format(n / 100);
export const dateLabel = (s: string) =>
  new Date(s.length === 10 ? s + "T12:00:00" : s).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
  });
let demoToken = sessionStorage.getItem("vyapaar-demo") || "";
let getToken = async () => demoToken;
export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const r = await fetch("/api/" + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      Authorization: "Bearer " + (await getToken()),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new Error(
      typeof j.detail === "string"
        ? j.detail
        : "Request failed (" + r.status + "). Check the inputs and retry.",
    );
  }
  return r.json();
}
export async function demo(shop = "sharma", role = "owner") {
  const r = await api<{ token: string }>("demo-session", "POST", {
    shop,
    role,
  });
  demoToken = r.token;
  sessionStorage.setItem("vyapaar-demo", demoToken);
}
export async function initAuth(c: Config) {
  if (c.auth === "demo") {
    if (!demoToken) await demo();
    return true;
  }
  const { initializeApp } = await import("firebase/app");
  const { getAuth } = await import("firebase/auth");
  const a = getAuth(initializeApp(c.firebase));
  await a.authStateReady();
  getToken = async () => (await a.currentUser?.getIdToken()) || "";
  return !!a.currentUser;
}
export async function login(email: string, password: string) {
  const { getAuth, signInWithEmailAndPassword } = await import("firebase/auth");
  await signInWithEmailAndPassword(getAuth(), email, password);
}
export const token = () => getToken();

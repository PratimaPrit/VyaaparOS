// Types only (erased at build): the Firebase SDK itself is still loaded lazily below.
import type { MultiFactorError, PhoneInfoOptions, PhoneMultiFactorInfo } from "firebase/auth";
export type Intent = {
  purchase: boolean;
  reminders: boolean;
  sku: string | null;
  quantity: number | null;
  mode: "buy" | "target";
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
  channel?: string;
};
/** One way of reaching customers, as described by the server (see server/notify). */
export type Channel = {
  name: string;
  medium: string;
  provider: string;
  live: boolean;
  confirmable: boolean;
  address: string | null;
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
  sms?: {invoice_id: string; phone: string; channel: string};
};
export type FlowSummary = Pick<Flow, "id" | "goal" | "created" | "version" | "status">;
export type Stock = {
  id: string;
  name: string;
  pack: string;
  stock: number;
  threshold: number;
  price?: number;
  /** Items sold loose (bags): grams or ml per sealed pack, the unit, and what is left in the open pack. */
  pack_size?: number;
  loose_unit?: string;
  loose?: number;
};
/** "5 kg bag" -> { amount: 5, unit: "kg", noun: "bag" }; null when the pack text has no size. */
export function packParts(pack: string) {
  const m = pack.trim().match(/^(\d+(?:\.\d+)?)\s*(kg|g|l|ml)\s+(.+)$/i);
  if (!m) return null;
  const unit = m[2].toLowerCase();
  return { amount: Number(m[1]), unit: unit === "l" ? "L" : unit, noun: m[3] };
}
/** The pack's noun for a count: "bag", "bags"; "pack", "packs" when the pack text has no size. */
export const packNoun = (pack: string, count: number) => {
  const noun = packParts(pack)?.noun ?? "pack";
  return count === 1 ? noun : noun + "s";
};
/** 50, "1 kg packet" -> "50 packets". */
export const packCount = (pack: string, count: number) => `${count} ${packNoun(pack, count)}`;
/** 10, "5 kg bag" -> "50 kg"; "" when the pack text has no size. Grams and ml become kg and L from 1000. */
export function packTotal(pack: string, count: number) {
  const p = packParts(pack);
  if (!p) return "";
  let amount = p.amount * count, unit = p.unit;
  if ((unit === "g" || unit === "ml") && amount >= 1000) {
    amount /= 1000;
    unit = unit === "g" ? "kg" : "L";
  }
  return `${+amount.toFixed(3)} ${unit}`;
}
/** 1500, "kg" -> "1.5 kg". */
export const measure = (amount: number, unit = "") => `${+(amount / 1000).toFixed(3)} ${unit}`.trim();
/** Grams (or ml) on hand for an item sold loose: sealed packs plus the open one. */
export const onHand = (s: Stock) => s.stock * (s.pack_size ?? 0) + (s.loose ?? 0);
export type Offer = {
  id: string;
  sku: string;
  supplier: string;
  unit_paise: number;
  fees: number;
  lead_days: number;
  capacity: number;
  active: boolean;
  expires?: string;
};
export type AvailabilityResult = { offer: Offer; affected: string[] };
export type Invoice = {
  id: string;
  customer: string;
  name: string;
  due: string;
  balance: number;
};
export type Data = {
  shop: string;
  /** `shop` is the internal tenant key; an admin's token has none. */
  user: { shop?: string; role: string; uid: string };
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
  channels: Record<string, Channel>;
  /** Firebase Auth Emulator URL, set only for local runs against the emulator. */
  emulator?: string;
};
export type Role = "admin" | "owner" | "staff";
export type Merchant = { id: string; name: string };
/**
 * `GET /api/me`: an admin's merchant is the one picked with `X-Merchant-Id`, else null.
 * `role` is null for a signed-in account that has no shop yet (register one or wait for the admin).
 */
export type Me = { uid: string; email?: string | null; role: Role | null; merchant: Merchant | null };
export type Member = { uid: string; email: string | null; role: "owner" | "staff" };
/** An email invitation to a merchant; "expired" is a pending invite past `expires`. */
export type Invite = {
  id: string;
  email: string;
  merchant: string;
  role: "owner" | "staff";
  status: "pending" | "accepted" | "revoked" | "expired";
  invited_by: string;
  created: string;
  expires: string;
  accepted_by?: string;
  accepted_at?: string;
};
export const roleLabel: Record<Role, string> = {
  admin: "Platform admin",
  owner: "Shop owner",
  staff: "Shop staff",
};
/** Owner actions (approve, bill, mark paid, alerts, restock) are open to the platform admin too. */
export const canApprove = (role: string) => role === "owner" || role === "admin";
// Two decimals only when the amount has paise: ₹441.50, ₹450.
export const inr = (n: number) =>
  new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: n % 100 ? 2 : 0,
    maximumFractionDigits: 2,
  }).format(n / 100);
/**
 * A failed API call; `status` is the HTTP status. `authRequired` is the
 * `X-Auth-Required` header, "second-factor" when a password sign-in still needs 2FA.
 */
export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly authRequired = "") {
    super(message);
  }
}
export const dateLabel = (s: string) =>
  new Date(s.length === 10 ? s + "T12:00:00" : s).toLocaleDateString("en-IN", {
    day: "numeric",
    month: "short",
  });
let demoToken = sessionStorage.getItem("vyapaar-demo") || "";
let getToken = async () => demoToken;
// The merchant an admin works in; sent as `X-Merchant-Id`. Owners and staff never set it.
let merchantId = sessionStorage.getItem("vyapaar-merchant") || "";
export const merchant = () => merchantId;
export function chooseMerchant(id: string) {
  merchantId = id;
  if (id) sessionStorage.setItem("vyapaar-merchant", id);
  else sessionStorage.removeItem("vyapaar-merchant");
}
/** Bearer token plus the admin's merchant, for every request to the API. */
export async function authHeaders(): Promise<Record<string, string>> {
  const headers: Record<string, string> = { Authorization: "Bearer " + (await getToken()) };
  if (merchantId) headers["X-Merchant-Id"] = merchantId;
  return headers;
}
export async function api<T>(
  path: string,
  method = "GET",
  body?: unknown,
): Promise<T> {
  const r = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json", ...(await authHeaders()) },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    const j = await r.json().catch(() => ({}));
    throw new ApiError(
      typeof j.detail === "string"
        ? j.detail
        : "Request failed (" + r.status + "). Check the inputs and retry.",
      r.status,
      r.headers.get("X-Auth-Required") ?? "",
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
  const { connectAuthEmulator, getAuth } = await import("firebase/auth");
  const a = getAuth(initializeApp(c.firebase));
  if (c.emulator) {
    connectAuthEmulator(a, c.emulator, { disableWarnings: true });
    // The emulator sends no real SMS and has no reCAPTCHA to solve.
    a.settings.appVerificationDisabledForTesting = true;
  }
  await a.authStateReady();
  getToken = async () => (await a.currentUser?.getIdToken()) || "";
  return !!a.currentUser;
}
/** Same rule as the bill form (server/phone.py): a 10-digit Indian mobile becomes +91XXXXXXXXXX. */
export function normalizePhone(value: string) {
  const digits = value.trim().replace(/[ ()-]/g, "");
  return /^(?:0|91)?[6-9][0-9]{9}$/.test(digits) ? "+91" + digits.slice(-10) : digits;
}
export const validPhone = (phone: string) => /^\+[1-9][0-9]{7,14}$/.test(phone);
export const PHONE_HELP =
  "Enter a 10-digit mobile number, or include the country code (for example +91 98765 43210).";
/** Creates a password account, names it, and emails the verification link. The new user stays signed in. */
export async function signUp(name: string, email: string, password: string) {
  const { createUserWithEmailAndPassword, getAuth, sendEmailVerification, updateProfile } =
    await import("firebase/auth");
  const { user } = await createUserWithEmailAndPassword(getAuth(), email, password);
  await updateProfile(user, { displayName: name });
  await sendEmailVerification(user);
}
async function currentUser() {
  const { getAuth } = await import("firebase/auth");
  const user = getAuth().currentUser;
  if (!user) throw new Error("Your session ended. Sign in again.");
  return user;
}
export async function resendVerification() {
  const { sendEmailVerification } = await import("firebase/auth");
  await sendEmailVerification(await currentUser());
}
/** The signed-in account's email and whether it is verified, re-read from Firebase. */
export async function accountStatus() {
  const user = await currentUser();
  await user.reload();
  return { email: user.email, verified: user.emailVerified };
}
/** Fetches a fresh ID token, so new custom claims (a new shop) reach the API. */
export async function refreshToken() {
  await (await currentUser()).getIdToken(true);
}
/** Emails the invitee a Firebase sign-in link that lands back here with `?invite=<id>`. */
export async function sendInviteEmail(email: string, inviteId: string) {
  const { getAuth, sendSignInLinkToEmail } = await import("firebase/auth");
  await sendSignInLinkToEmail(getAuth(), email, {
    url: location.origin + "/?invite=" + encodeURIComponent(inviteId),
    handleCodeInApp: true,
  });
}
const INVITE_EMAIL = "vyapaar-invite-email";
/** Firebase mode, after `initAuth`: is this page an emailed sign-in link? Resolves to the remembered email, if any. */
export async function emailLink(): Promise<{ email: string | null } | null> {
  const { getAuth, isSignInWithEmailLink } = await import("firebase/auth");
  return isSignInWithEmailLink(getAuth(), location.href)
    ? { email: localStorage.getItem(INVITE_EMAIL) }
    : null;
}
/** Signs in with the emailed invite link for `email`. */
export async function signInWithLink(email: string) {
  const { getAuth, signInWithEmailLink } = await import("firebase/auth");
  try {
    await signInWithEmailLink(getAuth(), email, location.href);
  } catch (e) {
    if (firebaseCode(e) === "auth/invalid-email")
      throw new Error("This link was sent to a different email address. Enter the address the invite went to.");
    throw e;
  }
  localStorage.removeItem(INVITE_EMAIL);
}
/** `POST /api/invites/accept`, then a fresh token so the new merchant claim reaches the API. */
export async function acceptInvite() {
  await api<{ merchant: Merchant; role: Role }>("invites/accept", "POST");
  await refreshToken();
}
/** Drops the sign-in link's query string from the address bar. */
export const clearEmailLink = () => history.replaceState(null, "", location.pathname);
/** Sends an SMS code through Firebase behind an invisible reCAPTCHA; resolves to the verification id. */
async function sendSmsCode(options: PhoneInfoOptions) {
  const { getAuth, PhoneAuthProvider, RecaptchaVerifier } = await import("firebase/auth");
  const auth = getAuth();
  const box = document.createElement("div");
  document.body.append(box);
  const verifier = new RecaptchaVerifier(auth, box, { size: "invisible" });
  try {
    return await new PhoneAuthProvider(auth).verifyPhoneNumber(options, verifier);
  } finally {
    verifier.clear();
    box.remove();
  }
}
/** A password sign-in waiting for its SMS code. `phone` is the masked number Firebase shows. */
export type SmsStep = {
  phone: string;
  resend: () => Promise<void>;
  confirm: (code: string) => Promise<void>;
};
/** Password sign-in. Resolves to the SMS step when the account has two-step verification. */
export async function login(email: string, password: string): Promise<SmsStep | null> {
  const {
    getAuth,
    getMultiFactorResolver,
    PhoneAuthProvider,
    PhoneMultiFactorGenerator,
    signInWithEmailAndPassword,
  } = await import("firebase/auth");
  const auth = getAuth();
  try {
    await signInWithEmailAndPassword(auth, email, password);
    return null;
  } catch (e) {
    if (firebaseCode(e) !== "auth/multi-factor-auth-required") throw e;
    // The code above identifies Firebase's MultiFactorError.
    const resolver = getMultiFactorResolver(auth, e as MultiFactorError);
    const hint = resolver.hints.find((h) => h.factorId === PhoneMultiFactorGenerator.FACTOR_ID);
    if (!hint) throw new Error("This account's second step is not an SMS code. Ask the admin for help.");
    let verificationId = "";
    const step: SmsStep = {
      // Phone hints are PhoneMultiFactorInfo (factorId checked above).
      phone: (hint as PhoneMultiFactorInfo).phoneNumber,
      resend: async () => {
        verificationId = await sendSmsCode({ multiFactorHint: hint, session: resolver.session });
      },
      confirm: async (code) => {
        await resolver.resolveSignIn(
          PhoneMultiFactorGenerator.assertion(PhoneAuthProvider.credential(verificationId, code)),
        );
      },
    };
    await step.resend();
    return step;
  }
}
/**
 * Enrolls the signed-in password user's mobile as the second factor: sends the code and
 * resolves to the function that confirms it. An unverified email gets a verification link instead.
 */
export async function startEnrollment(phoneNumber: string) {
  const { multiFactor, PhoneAuthProvider, PhoneMultiFactorGenerator, sendEmailVerification } =
    await import("firebase/auth");
  const user = await currentUser();
  let verificationId: string;
  try {
    verificationId = await sendSmsCode({ phoneNumber, session: await multiFactor(user).getSession() });
  } catch (e) {
    if (firebaseCode(e) !== "auth/unverified-email") throw e;
    await sendEmailVerification(user);
    throw new Error(
      `Verify your email first: we sent a link to ${user.email}. Open it, then sign in again to set up two-step verification.`,
    );
  }
  return async (code: string) => {
    await multiFactor(user).enroll(
      PhoneMultiFactorGenerator.assertion(PhoneAuthProvider.credential(verificationId, code)),
      "Mobile",
    );
  };
}
export async function loginWithGoogle() {
  const { getAuth, GoogleAuthProvider, signInWithPopup } = await import("firebase/auth");
  await signInWithPopup(getAuth(), new GoogleAuthProvider());
}
// FirebaseError carries an "auth/…" code.
const firebaseCode = (e: unknown) => (e instanceof Error && "code" in e ? e.code : "");
/** A readable message for a failed Firebase sign-in; "" when the user closed the Google window. */
export function signInError(e: unknown) {
  switch (firebaseCode(e)) {
    case "auth/invalid-credential":
    case "auth/invalid-login-credentials":
    case "auth/wrong-password":
    case "auth/user-not-found":
    case "auth/invalid-email":
      return "Wrong email or password.";
    case "auth/popup-closed-by-user":
    case "auth/cancelled-popup-request":
      return "";
    case "auth/popup-blocked":
      return "The browser blocked the Google sign-in window. Allow pop-ups for this site and try again.";
    case "auth/invalid-verification-code":
      return "That code is wrong. Check the SMS and try again.";
    case "auth/code-expired":
      return "The code expired. Send a new one.";
    case "auth/missing-verification-code":
      return "Enter the 6-digit code from the SMS.";
    case "auth/invalid-phone-number":
    case "auth/missing-phone-number":
      return PHONE_HELP;
    case "auth/invalid-action-code":
    case "auth/expired-action-code":
      return "This sign-in link has expired or was already used. Ask the admin to resend the invite.";
    case "auth/email-already-in-use":
      return "An account with this email already exists. Sign in instead.";
    case "auth/weak-password":
      return "Choose a stronger password (at least 8 characters).";
    case "auth/network-request-failed":
      return "Could not reach the sign-in service. Check the connection and try again.";
    default:
      return (e as Error).message;
  }
}
// Lazy like the rest of the Firebase SDK: demo mode never downloads it.
export async function logout() {
  chooseMerchant("");
  const { getAuth, signOut } = await import("firebase/auth");
  await signOut(getAuth());
}
export const token = () => getToken();
export type InvoiceItem = {
  description: string;
  pack: string;
  quantity: number;
  unit_paise: number;
};
export type CaptureDraft = {
  id: string;
  name: string;
  customer: string;
  issued: string;
  due: string;
  items: InvoiceItem[];
  balance: number;
  phone: string;
};
export type Capture = {
  draft: CaptureDraft;
  confidence: Record<string, "high" | "low">;
  notes: string[];
  photo: string;
};
export type CapturedInvoice = Invoice & {
  items: InvoiceItem[];
  issued: string | null;
  phone: string;
  photo: string | null;
  source: "capture";
};
export type BillItem = InvoiceItem & { sku?: string };
// Dashboard invoice rows fetched with `billing=true`; older ledger rows have no items or dates.
export type Bill = Invoice & {
  phone: string | null;
  issued: string | null;
  items: BillItem[] | null;
  source: string | null;
  paid_at: string | null;
  /** Balance at the time it was marked paid, in paise. */
  paid_amount?: number | null;
  created?: string;
};
/** Paise for one line; a loose quantity (kg or L, to the gram) rounds half up, as on the server. */
export const lineTotal = (i: { quantity: number; unit_paise: number }) =>
  Number.isInteger(i.quantity)
    ? i.quantity * i.unit_paise
    : Math.floor((Math.round(i.quantity * 1000) * i.unit_paise + 500) / 1000);
export const billTotal = (b: Bill) =>
  b.items?.length
    ? b.items.reduce((sum, i) => sum + lineTotal(i), 0)
    : b.paid_amount ?? b.balance;

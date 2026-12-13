import { useEffect, useRef, useState } from "react";
import {
  acceptInvite,
  accountStatus,
  api,
  ApiError,
  clearEmailLink,
  login,
  loginWithGoogle,
  type Me,
  type Merchant,
  normalizePhone,
  PHONE_HELP,
  refreshToken,
  resendVerification,
  signInError,
  signInWithLink,
  signUp,
  type SmsStep,
  startEnrollment,
  validPhone,
} from "./api";

/** What the app still needs before the workspace opens (decided from the API's answers). */
export type Gate =
  | { kind: "login"; error?: string }
  // 403 with `X-Auth-Required: second-factor`: a password sign-in without an SMS factor.
  | { kind: "second-factor" }
  // `/api/me` answered `role: null`: signed in, but no shop yet.
  | { kind: "no-role"; me: Me }
  | { kind: "denied"; message: string }
  // The page is an emailed invite link; `email` is known when this browser remembered it.
  | { kind: "email-link"; email: string | null };

/** Sign-up details that must survive email verification and the 2FA round trip. */
type Pending = { mobile: string; shop: string };
const pendingKey = (email: string) =>
  "vyapaar-signup:" + email.trim().toLowerCase();
function readPending(email?: string | null): Pending | null {
  if (!email) return null;
  try {
    return JSON.parse(localStorage.getItem(pendingKey(email)) || "null");
  } catch {
    return null;
  }
}
export function forgetSignup(email: string) {
  localStorage.removeItem(pendingKey(email));
}

function GoogleMark() {
  return (
    <svg viewBox="0 0 48 48" width="18" height="18" aria-hidden="true">
      <path
        fill="#EA4335"
        d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"
      />
      <path
        fill="#4285F4"
        d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"
      />
      <path
        fill="#FBBC05"
        d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z"
      />
      <path
        fill="#34A853"
        d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"
      />
    </svg>
  );
}

/**
 * Every screen before the workspace: sign-in (Google, or password + SMS code), sign-up,
 * email verification, 2FA enrollment, and creating or waiting for a shop.
 * `onSignedIn` loads `/api/me`; the parent then opens the app or sets the next `gate`.
 */
export function SignIn({
  gate,
  onSignedIn,
  onSignOut,
}: {
  gate: Gate;
  onSignedIn: () => Promise<void>;
  onSignOut: () => Promise<void>;
}) {
  const [mode, setMode] = useState<"login" | "signup" | "verify" | "sms">(
      "login",
    ),
    // True right after sign-up; otherwise the verify screen means sign-in found an unverified email.
    [justSignedUp, setJustSignedUp] = useState(false),
    [name, setName] = useState(""),
    [email, setEmail] = useState(""),
    [password, setPassword] = useState(""),
    [confirm, setConfirm] = useState(""),
    [mobile, setMobile] = useState("+91 "),
    [shop, setShop] = useState(""),
    [smsStep, setSmsStep] = useState<SmsStep | null>(null),
    [enrollStep, setEnrollStep] = useState<{
      phone: string;
      confirm: (code: string) => Promise<void>;
    } | null>(null),
    [code, setCode] = useState(""),
    [busy, setBusy] = useState(false),
    [error, setError] = useState(""),
    [note, setNote] = useState("");
  const linkStarted = useRef(false);
  // The account (uid) whose invite was already looked up on arrival, so a no-shop screen checks once.
  const inviteChecked = useRef<string | null>(null);
  // Signed in with the invite link: it is used up, so the email form must not come back.
  const [linkUsed, setLinkUsed] = useState(false);

  // Carry the sign-up choices into the later screens; finish an invite link whose email is known.
  useEffect(() => {
    if (gate.kind === "email-link" && gate.email && !linkStarted.current) {
      linkStarted.current = true;
      setEmail(gate.email);
      void finishLink(gate.email);
    } else if (gate.kind === "no-role") {
      const p = readPending(gate.me.email);
      if (p) setShop(p.shop);
      // Only the admin adds people, by email invite: join it straight away if there is one.
      if (inviteChecked.current !== gate.me.uid) {
        inviteChecked.current = gate.me.uid;
        void joinInvite(true);
      }
    } else if (gate.kind === "second-factor") {
      setEnrollStep(null);
      setCode("");
      accountStatus()
        .then((a) => {
          const p = readPending(a.email);
          if (p) setMobile(p.mobile);
        })
        .catch(() => {});
    }
  }, [gate]);

  /** Runs one step with a busy state; Firebase and API errors become readable messages. */
  async function run(step: () => Promise<void>) {
    setBusy(true);
    setError("");
    setNote("");
    try {
      await step();
    } catch (e) {
      setError(signInError(e));
    } finally {
      setBusy(false);
    }
  }
  /** Invite link: sign in with it, accept the invitation, then open the app on a clean URL. */
  const finishLink = (address: string) =>
    run(async () => {
      await signInWithLink(address.trim());
      setLinkUsed(true);
      try {
        await acceptInvite();
      } catch (e) {
        // Already a member: just open the app. 2FA still missing: loading the session shows that step.
        if (!(
          e instanceof ApiError &&
          (e.status === 409 || e.authRequired === "second-factor")
        ))
          throw e;
      }
      clearEmailLink();
      await onSignedIn();
    });
  /** Joins the shop this account was invited to. `quiet`: no message when there is no invite. */
  const joinInvite = (quiet: boolean) =>
    run(async () => {
      try {
        await acceptInvite();
      } catch (e) {
        if (e instanceof ApiError && e.status === 404 && quiet) return;
        // 409: already a member (added directly); a fresh token carries the merchant.
        if (!(e instanceof ApiError && e.status === 409)) throw e;
        await refreshToken();
      }
      await onSignedIn();
    });
  async function leave(message = "") {
    // A used sign-in link must not be retried on the next load.
    clearEmailLink();
    await onSignOut();
    setMode("login");
    setSmsStep(null);
    setEnrollStep(null);
    setCode("");
    setPassword("");
    setConfirm("");
    setNote(message);
  }
  const passwordSignIn = () =>
    run(async () => {
      const step = await login(email.trim(), password);
      setCode("");
      if (step) {
        setSmsStep(step);
        setMode("sms");
        return;
      }
      // Firebase allows SMS enrollment only for a verified email.
      if (!(await accountStatus()).verified) {
        setJustSignedUp(false);
        setMode("verify");
        return;
      }
      await onSignedIn();
    });
  const createAccount = () =>
    run(async () => {
      const phone = normalizePhone(mobile);
      if (name.trim().length < 1) throw new Error("Enter your name.");
      if (password.length < 8)
        throw new Error("Use a password of at least 8 characters.");
      if (password !== confirm)
        throw new Error("The two passwords do not match.");
      if (!validPhone(phone)) throw new Error(PHONE_HELP);
      if (shop.trim().length < 2 || shop.trim().length > 80)
        throw new Error("Enter a shop name of 2 to 80 characters.");
      await signUp(name.trim(), email.trim(), password);
      const pending: Pending = { mobile: phone, shop: shop.trim() };
      localStorage.setItem(pendingKey(email), JSON.stringify(pending));
      setPassword("");
      setConfirm("");
      setJustSignedUp(true);
      setMode("verify");
    });

  const messages = (
    <>
      {(error || (gate.kind === "login" && gate.error)) && (
        <p role="alert" className="error">
          {error || (gate.kind === "login" && gate.error)}
        </p>
      )}
      {note && (
        <p role="status" className="login-note">
          {note}
        </p>
      )}
    </>
  );
  const codeInput = (
    <label>
      SMS code
      <input
        inputMode="numeric"
        autoComplete="one-time-code"
        pattern="[0-9]{6}"
        maxLength={6}
        required
        autoFocus
        value={code}
        onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
      />
    </label>
  );
  const signOutButton = (
    <button
      type="button"
      className="link"
      disabled={busy}
      onClick={() => void leave()}
    >
      Sign out
    </button>
  );

  if (gate.kind === "email-link")
    return (
      <section className="two-step">
        <h2>{gate.email && busy ? "Signing you in…" : "Confirm your email"}</h2>
        {!linkUsed && (!gate.email || error) && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void finishLink(email);
            }}
          >
            <p className="muted">
              Enter the email address your invitation was sent to.
            </p>
            <label>
              Email
              <input
                type="email"
                autoComplete="email"
                required
                autoFocus
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </label>
            <button className="primary" disabled={busy}>
              {busy ? "Signing in…" : "Continue"}
            </button>
          </form>
        )}
        {messages}
        {signOutButton}
      </section>
    );

  if (gate.kind === "denied")
    return (
      <section className="no-access">
        <h2>No access yet</h2>
        <p role="alert">{gate.message}</p>
        <button className="primary" onClick={() => void leave()}>
          Sign out
        </button>
      </section>
    );

  if (gate.kind === "no-role") {
    const who = gate.me.email ?? "your account";
    return (
      <section className="two-step">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void run(async () => {
              const name = shop.trim();
              if (name.length < 2 || name.length > 80)
                throw new Error("Enter a shop name of 2 to 80 characters.");
              await api<{ merchant: Merchant }>("merchants/register", "POST", {
                name,
              });
              if (gate.me.email) forgetSignup(gate.me.email);
              // The new shop arrives as a custom claim on a fresh ID token.
              await refreshToken();
              await onSignedIn();
            });
          }}
        >
          <h2>Create your shop</h2>
          <p className="muted">You will be the shop owner.</p>
          <label>
            Shop name
            <input
              required
              minLength={2}
              maxLength={80}
              value={shop}
              onChange={(e) => setShop(e.target.value)}
            />
          </label>
          <button className="primary" disabled={busy}>
            {busy ? "Creating…" : "Create shop"}
          </button>
          <p className="muted">
            Invited to someone else's shop? Open the link in the invite email
            sent to {who}, or{" "}
            <button
              type="button"
              className="link"
              disabled={busy}
              onClick={() => void joinInvite(false)}
            >
              check for my invite
            </button>
            .
          </p>
        </form>
        {messages}
        {signOutButton}
      </section>
    );
  }

  if (gate.kind === "second-factor")
    return (
      <section className="two-step">
        <h2>Set up two-step verification</h2>
        <p className="muted">
          Every password sign-in also needs a code we send by SMS. Add your
          mobile number to finish signing in.
        </p>
        {enrollStep ? (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                await enrollStep.confirm(code.trim());
                await leave(
                  "Two-step verification is on. Sign in again with your password and the SMS code.",
                );
              });
            }}
          >
            <p>Enter the 6-digit code sent to {enrollStep.phone}.</p>
            {codeInput}
            <button className="primary" disabled={busy || code.length !== 6}>
              {busy ? "Checking…" : "Turn on two-step verification"}
            </button>
            <button
              type="button"
              className="link"
              disabled={busy}
              onClick={() => {
                setEnrollStep(null);
                setCode("");
                setError("");
              }}
            >
              Use a different number or send a new code
            </button>
          </form>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void run(async () => {
                const phone = normalizePhone(mobile);
                if (!validPhone(phone)) throw new Error(PHONE_HELP);
                setEnrollStep({ phone, confirm: await startEnrollment(phone) });
                setCode("");
              });
            }}
          >
            <label>
              Mobile number
              <input
                type="tel"
                autoComplete="tel"
                maxLength={35}
                required
                value={mobile}
                onChange={(e) => setMobile(e.target.value)}
              />
            </label>
            <button className="primary" disabled={busy}>
              {busy ? "Sending…" : "Send code"}
            </button>
          </form>
        )}
        {messages}
        {signOutButton}
      </section>
    );

  if (mode === "verify")
    return (
      <section className="two-step">
        <h2>
          {justSignedUp
            ? "Verify your email, then sign in"
            : "Verify your email first"}
        </h2>
        <p className="muted">
          {justSignedUp
            ? `We sent a verification link to ${email.trim()}. Open it, then continue.`
            : "Open the verification link we emailed you, then continue. Two-step verification needs a verified email."}
        </p>
        <button
          className="primary"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              if (!(await accountStatus()).verified)
                throw new Error(
                  "Your email is not verified yet. Open the link in the email, then try again.",
                );
              // A fresh token carries the verified email to the API.
              await refreshToken();
              await onSignedIn();
            })
          }
        >
          {busy ? "Checking…" : "I verified my email, continue"}
        </button>
        <button
          disabled={busy}
          onClick={() =>
            void run(async () => {
              await resendVerification();
              setNote("We sent a new verification email.");
            })
          }
        >
          Resend email
        </button>
        {messages}
        <button
          type="button"
          className="link"
          disabled={busy}
          onClick={() => void leave()}
        >
          Back to sign in
        </button>
      </section>
    );

  if (mode === "sms" && smsStep)
    return (
      <form
        className="two-step"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => {
            await smsStep.confirm(code.trim());
            await onSignedIn();
          });
        }}
      >
        <h2>Enter the SMS code</h2>
        <p className="muted">We sent a 6-digit code to {smsStep.phone}.</p>
        {codeInput}
        <button className="primary" disabled={busy || code.length !== 6}>
          {busy ? "Checking…" : "Verify and sign in"}
        </button>
        <button
          type="button"
          className="link"
          disabled={busy}
          onClick={() =>
            void run(async () => {
              await smsStep.resend();
              setCode("");
              setNote("We sent a new code to " + smsStep.phone + ".");
            })
          }
        >
          Send a new code
        </button>
        <button
          type="button"
          className="link"
          disabled={busy}
          onClick={() => void leave()}
        >
          Back to sign in
        </button>
        {messages}
      </form>
    );

  if (mode === "signup")
    return (
      <>
        <h2>Create an account</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void createAccount();
          }}
        >
          <label>
            Your name
            <input
              autoComplete="name"
              required
              maxLength={80}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <label>
            Email
            <input
              type="email"
              autoComplete="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>
          <label>
            Confirm password
            <input
              type="password"
              autoComplete="new-password"
              required
              minLength={8}
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />
          </label>
          <label>
            Mobile number
            <input
              type="tel"
              autoComplete="tel"
              required
              maxLength={35}
              value={mobile}
              onChange={(e) => setMobile(e.target.value)}
            />
            <small>
              Sign-ins with your password also need a code sent to this number.
            </small>
          </label>
          <label>
            Shop name
            <input
              required
              minLength={2}
              maxLength={80}
              value={shop}
              onChange={(e) => setShop(e.target.value)}
            />
            <small>
              You become this shop's owner. Joining someone else's shop works
              only through the admin's email invite.
            </small>
          </label>
          <button className="primary" disabled={busy}>
            {busy ? "Creating account…" : "Create account"}
          </button>
        </form>
        {messages}
        <button
          type="button"
          className="link switch-mode"
          disabled={busy}
          onClick={() => {
            setMode("login");
            setError("");
            setNote("");
          }}
        >
          Already have an account? Sign in
        </button>
      </>
    );

  return (
    <>
      <p className="tagline">
        Voice-first ordering and payment follow-ups for your shop.
      </p>
      <h2>Sign in</h2>
      <button
        className="google"
        disabled={busy}
        onClick={() =>
          void run(async () => {
            await loginWithGoogle();
            await onSignedIn();
          })
        }
      >
        <GoogleMark /> Sign in with Google
      </button>
      <div className="divider">or</div>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void passwordSignIn();
        }}
      >
        <label>
          Email
          <input
            type="email"
            autoComplete="username"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
        </label>
        <button className="primary" disabled={busy}>
          {busy ? "Signing in…" : "Sign in with email"}
        </button>
      </form>
      {messages}
      <button
        type="button"
        className="link switch-mode"
        disabled={busy}
        onClick={() => {
          setMode("signup");
          setError("");
          setNote("");
        }}
      >
        New here? Create an account
      </button>
    </>
  );
}

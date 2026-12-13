import { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";
import { api, dateLabel, roleLabel, sendInviteEmail, type Invite, type Member, type Merchant } from "./api";

/** The merchant id with a copy button. */
export function MerchantId({ id }: { id: string }) {
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const timer = setTimeout(() => setCopied(false), 1500);
    return () => clearTimeout(timer);
  }, [copied]);
  return (
    <span className="merchant-id">
      <code>{id}</code>
      <button
        type="button"
        aria-label="Copy merchant ID"
        title={copied ? "Copied" : "Copy merchant ID"}
        onClick={() => navigator.clipboard.writeText(id).then(() => setCopied(true), () => {})}
      >
        {copied ? <Check size={13} /> : <Copy size={13} />}
      </button>
    </span>
  );
}

function useMerchants() {
  const [merchants, setMerchants] = useState<Merchant[] | null>(null),
    [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    api<Merchant[]>("merchants")
      .then((rows) => live && setMerchants(rows))
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
  }, []);
  return { merchants, err };
}

/** Header control for the platform admin: pick a merchant from the list or type its merchant ID. */
export function MerchantSwitcher({
  current,
  onSwitch,
}: {
  current: Merchant | null;
  onSwitch: (id: string) => Promise<void>;
}) {
  const { merchants, err: loadErr } = useMerchants();
  const [typed, setTyped] = useState(""),
    [busy, setBusy] = useState(false),
    [err, setErr] = useState("");
  async function open(id: string) {
    id = id.trim();
    if (!id || busy) return;
    setBusy(true);
    setErr("");
    try {
      await onSwitch(id);
      setTyped("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <form
      className="merchant-switch"
      aria-label="Switch merchant"
      onSubmit={(e) => {
        e.preventDefault();
        void open(typed);
      }}
    >
      <select
        aria-label="Merchant"
        value={current?.id ?? ""}
        disabled={busy}
        onChange={(e) => void open(e.target.value)}
      >
        {!current && <option value="">Choose a merchant…</option>}
        {current && !merchants?.some((m) => m.id === current.id) && (
          <option value={current.id}>{current.name}</option>
        )}
        {merchants?.map((m) => (
          <option key={m.id} value={m.id}>
            {m.name}
          </option>
        ))}
      </select>
      <input
        aria-label="Merchant ID"
        placeholder="merchant_…"
        spellCheck={false}
        autoComplete="off"
        value={typed}
        onChange={(e) => setTyped(e.target.value)}
      />
      <button aria-label="Open merchant" disabled={busy || !typed.trim()}>
        Open
      </button>
      {(err || loadErr) && (
        <p className="merchant-error" role="alert">
          {err || loadErr}
        </p>
      )}
    </form>
  );
}

/** Admin tab: every merchant, and the members of the selected one. */
export function AdminPanel({
  current,
  emails,
  onOpen,
}: {
  current: Merchant | null;
  /** Firebase sign-in is on, so invites can be emailed as sign-in links. */
  emails: boolean;
  onOpen: (id: string) => Promise<void>;
}) {
  const { merchants, err: loadErr } = useMerchants();
  const [opening, setOpening] = useState(""),
    [err, setErr] = useState("");
  async function open(id: string) {
    setOpening(id);
    setErr("");
    try {
      await onOpen(id);
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setOpening("");
    }
  }
  return (
    <>
      <div className="heading-row">
        <div>
          <div className="eyebrow">Platform admin</div>
          <h1>{current ? "Admin" : "Choose a merchant"}</h1>
        </div>
      </div>
      {!current && (
        <p className="admin-intro muted">
          Open a merchant to work in its shop, or enter a merchant ID at the top.
        </p>
      )}
      <section className="panel">
        <div className="section-title">
          <h2>Merchants</h2>
        </div>
        {(err || loadErr) && (
          <p className="supplier-error" role="alert">
            {err || loadErr}
          </p>
        )}
        {!merchants ? (
          !loadErr && <p className="muted">Loading merchants…</p>
        ) : (
          <div className="table-scroll">
            <table className="stack-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Merchant ID</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {!merchants.length && (
                  <tr>
                    <td colSpan={3} className="muted">
                      No merchants yet.
                    </td>
                  </tr>
                )}
                {merchants.map((m) => (
                  <tr key={m.id}>
                    <td data-label="Name">
                      <strong>{m.name}</strong>
                    </td>
                    <td data-label="Merchant ID">
                      <MerchantId id={m.id} />
                    </td>
                    <td>
                      {current?.id === m.id ? (
                        <span className="badge completed">Open</span>
                      ) : (
                        <button
                          className="link"
                          aria-label={"Open " + m.name}
                          disabled={opening !== ""}
                          onClick={() => void open(m.id)}
                        >
                          {opening === m.id ? "Opening…" : "Open"}
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {current && <Team key={current.id} merchant={current} admin emails={emails} />}
    </>
  );
}

/**
 * A merchant's people: email invitations and members. The admin (Admin tab) may invite owners and
 * add existing accounts directly; an owner (Team tab) invites staff only.
 */
export function Team({ merchant, admin, emails }: { merchant: Merchant; admin: boolean; emails: boolean }) {
  return (
    <>
      <Invites merchant={merchant} admin={admin} emails={emails} />
      <Members merchant={merchant} admin={admin} />
    </>
  );
}

const inviteStatus: Record<Invite["status"], [label: string, badge: string]> = {
  pending: ["Pending", "review"],
  accepted: ["Accepted", "completed"],
  revoked: ["Revoked", "failed"],
  expired: ["Expired", "failed"],
};

/** Email invitations: the invitee joins on first sign-in through the emailed Firebase link. */
function Invites({ merchant, admin, emails }: { merchant: Merchant; admin: boolean; emails: boolean }) {
  const path = "merchants/" + encodeURIComponent(merchant.id) + "/invites";
  const [invites, setInvites] = useState<Invite[] | null>(null),
    [email, setEmail] = useState(""),
    [role, setRole] = useState<Invite["role"]>("staff"),
    [busy, setBusy] = useState(""),
    [err, setErr] = useState(""),
    [notice, setNotice] = useState("");
  useEffect(() => {
    let live = true;
    api<Invite[]>(path)
      .then((rows) => live && setInvites(rows))
      .catch((e) => live && setErr((e as Error).message));
    return () => {
      live = false;
    };
  }, [path]);
  /** Emails the sign-in link (Firebase mode only); `verb` names the note on success. */
  async function deliver(invite: Invite, verb: string) {
    if (!emails) {
      setNotice("Invite saved (email sending needs Firebase sign-in)");
      return;
    }
    try {
      await sendInviteEmail(invite.email, invite.id);
      setNotice(`${verb} ${invite.email}.`);
    } catch (e) {
      setErr(`Invite saved, but the email could not be sent: ${(e as Error).message} Use Resend to try again.`);
    }
  }
  async function act(key: string, step: () => Promise<void>) {
    setBusy(key);
    setErr("");
    setNotice("");
    try {
      await step();
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  const invite = () =>
    act("new", async () => {
      const created = await api<Invite>(path, "POST", { email: email.trim(), role });
      setEmail("");
      // A new invite revokes an older pending one for the same email, so reload the list.
      setInvites(await api<Invite[]>(path));
      await deliver(created, "Invite sent to");
    });
  return (
    <section className="panel members">
      <div className="section-title">
        <h2>Invitations to {merchant.name}</h2>
      </div>
      <form
        className="member-form"
        aria-label="Invite by email"
        onSubmit={(e) => {
          e.preventDefault();
          void invite();
        }}
      >
        <label>
          Email
          <input
            type="email"
            required
            value={email}
            placeholder="name@example.com"
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        {admin ? (
          <label>
            Role
            <select value={role} onChange={(e) => setRole(e.target.value as Invite["role"])}>
              <option value="owner">Shop owner</option>
              <option value="staff">Shop staff</option>
            </select>
          </label>
        ) : (
          // Owners invite staff only; the role stays "staff".
          <p className="fixed-role">
            Role <strong>{roleLabel.staff}</strong>
          </p>
        )}
        <button className="primary" disabled={busy !== "" || !email.trim()}>
          {busy === "new" ? "Sending…" : "Send invite"}
        </button>
      </form>
      <p className="muted member-hint">
        The invitee gets a sign-in link by email and joins on first sign-in with that address. Links expire after 7 days.
      </p>
      {err && (
        <p className="supplier-error" role="alert">
          {err}
        </p>
      )}
      {notice && (
        <p className="supplier-notice" role="status">
          {notice}
        </p>
      )}
      {!invites ? (
        !err && <p className="muted">Loading invitations…</p>
      ) : !invites.length ? (
        <p className="muted">No invitations yet.</p>
      ) : (
        <div className="table-scroll">
          <table className="stack-table" aria-label={"Invitations to " + merchant.name}>
            <thead>
              <tr>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th>Sent</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {invites.map((i) => (
                <tr key={i.id}>
                  <td data-label="Email">{i.email}</td>
                  <td data-label="Role">{roleLabel[i.role]}</td>
                  <td data-label="Status">
                    <span className={"badge " + inviteStatus[i.status][1]}>{inviteStatus[i.status][0]}</span>
                  </td>
                  <td data-label="Sent">{dateLabel(i.created)}</td>
                  <td className="bill-row-actions">
                    {emails && i.status === "pending" && (
                      <button
                        className="link"
                        disabled={busy !== ""}
                        aria-label={"Resend invite to " + i.email}
                        onClick={() => void act(i.id, () => deliver(i, "Invite sent again to"))}
                      >
                        Resend
                      </button>
                    )}
                    {(i.status === "pending" || i.status === "expired") && (
                      <button
                        className="link"
                        disabled={busy !== ""}
                        aria-label={"Revoke invite to " + i.email}
                        onClick={() =>
                          void act(i.id, async () => {
                            const revoked = await api<Invite>(path + "/" + encodeURIComponent(i.id), "DELETE");
                            setInvites((rows) => rows && rows.map((x) => (x.id === revoked.id ? revoked : x)));
                            setNotice(`Revoked the invite to ${revoked.email}.`);
                          })
                        }
                      >
                        Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Members({ merchant, admin }: { merchant: Merchant; admin: boolean }) {
  const path = "merchants/" + encodeURIComponent(merchant.id) + "/members";
  const [members, setMembers] = useState<Member[] | null>(null),
    [loadErr, setLoadErr] = useState(""),
    [email, setEmail] = useState(""),
    [role, setRole] = useState<Member["role"]>("staff"),
    [busy, setBusy] = useState(false),
    [err, setErr] = useState(""),
    [notice, setNotice] = useState("");
  useEffect(() => {
    let live = true;
    api<Member[]>(path)
      .then((rows) => live && setMembers(rows))
      .catch((e) => live && setLoadErr((e as Error).message));
    return () => {
      live = false;
    };
  }, [path]);
  async function add() {
    setBusy(true);
    setErr("");
    setNotice("");
    try {
      const member = await api<Member>(path, "POST", { email: email.trim(), role });
      setMembers((rows) => [...(rows ?? []).filter((m) => m.uid !== member.uid), member]);
      setNotice(`Added ${member.email ?? email.trim()} as ${roleLabel[member.role].toLowerCase()}.`);
      setEmail("");
    } catch (e) {
      setErr((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel members">
      <div className="section-title">
        <h2>Members of {merchant.name}</h2>
      </div>
      {loadErr && (
        <p className="supplier-error" role="alert">
          {loadErr}
        </p>
      )}
      {!members ? (
        !loadErr && <p className="muted">Loading members…</p>
      ) : !members.length ? (
        <p className="muted">No members yet.</p>
      ) : (
        <div className="table-scroll">
          <table className="stack-table" aria-label={"Members of " + merchant.name}>
            <thead>
              <tr>
                <th>Email</th>
                <th>Role</th>
              </tr>
            </thead>
            <tbody>
              {members.map((m) => (
                <tr key={m.uid}>
                  <td data-label="Email">{m.email ?? m.uid}</td>
                  <td data-label="Role">{roleLabel[m.role]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {admin && (
      <>
      <form
        className="member-form"
        aria-label="Add member"
        onSubmit={(e) => {
          e.preventDefault();
          void add();
        }}
      >
        <label>
          Email
          <input
            type="email"
            required
            value={email}
            placeholder="name@example.com"
            onChange={(e) => setEmail(e.target.value)}
          />
        </label>
        <label>
          Role
          <select value={role} onChange={(e) => setRole(e.target.value as Member["role"])}>
            <option value="owner">Shop owner</option>
            <option value="staff">Shop staff</option>
          </select>
        </label>
        <button className="primary" disabled={busy || !email.trim()}>
          {busy ? "Adding…" : "Add member"}
        </button>
      </form>
      <p className="muted member-hint">
        The person must have signed in once (with Google or email) before you can add them.
      </p>
      </>
      )}
      {err && (
        <p className="supplier-error" role="alert">
          {err}
        </p>
      )}
      {notice && (
        <p className="supplier-notice" role="status">
          {notice}
        </p>
      )}
    </section>
  );
}

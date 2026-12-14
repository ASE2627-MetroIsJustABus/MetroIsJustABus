import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import i18n from "i18next";
import { initReactI18next, useTranslation } from "react-i18next";
import { clients, errorKey, requestId, type Session } from "./api/client";
import { messageKey } from "./api/errors";
import en from "./en.json";
import { formatAmount, orderTickets, termEntries, ticketFacts } from "./tickets";
import { contactChanges, contactErrors, deletionProblems, deletionResultKey, type Contact } from "./profile";
import { parseView, viewHash, type View } from "./consultation";
import { DegradedNotice } from "./DegradedNotice";
import { OFFICIAL_PLANNER_URL } from "./credit";
import { DisruptionsView, LineView, LinesView, SearchBox, StopView, StopsView, TripView } from "./ConsultationViews";
import "./style.css";

void i18n.use(initReactI18next).init({ lng: "en", fallbackLng: "en", resources: { en: { translation: en } } });
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

// NFR-061 (3.3.1): a field in error says so and points to the message that explains it.
function invalid(error: boolean, ...messageIds: string[]): { "aria-invalid"?: true; "aria-describedby"?: string } {
  return error ? { "aria-invalid": true, "aria-describedby": messageIds.join(" ") } : {};
}

function Auth({ signedIn }: { signedIn: (session: Session) => void }) {
  const { t } = useTranslation();
  const [register, setRegister] = useState(true);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const api = useMemo(() => clients(), []);
  const submit = useMutation({ mutationFn: async () => {
    if (register) {
      const result = await api.core.POST("/api/core/v1/auth/register", { body: { email, password, fullName: name, phone: "" } });
      if (!result.data) throw new Error(errorKey(result.response.status));
    }
    const result = await api.core.POST("/api/core/v1/auth/login", { body: { email, password } });
    if (!result.data) throw new Error(errorKey(result.response.status));
    return result.data;
  }, onSuccess: (session) => { setPassword(""); signedIn(session); } });
  function onSubmit(event: FormEvent) { event.preventDefault(); submit.mutate(); }
  return <section className="card"><h2>{t("account")}</h2><form onSubmit={onSubmit}>
    {register && <label>{t("name")}<input autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} {...invalid(submit.isError, "auth-error")} /></label>}
    <label>{t("email")}<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} {...invalid(submit.isError, "auth-error")} /></label>
    <label>{t("password")}<input type="password" autoComplete={register ? "new-password" : "current-password"} required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} {...invalid(submit.isError, "auth-error")} /></label>
    {submit.isError && <p role="alert" id="auth-error">{t(messageKey(submit.error, en))}</p>}
    <button disabled={submit.isPending}>{t(submit.isPending ? "busy" : register ? "register" : "login")}</button>
  </form><button className="secondary" onClick={() => { setRegister(!register); submit.reset(); }}>{t(register ? "loginMode" : "registerMode")}</button></section>;
}

// FR-022 / A-14: the passenger's own profile. Login email and full name are read-only; contact data is editable.
function Profile({ token, userId, onDeleted }: { token: string; userId: string; onDeleted: () => void }) {
  const { t } = useTranslation();
  const api = useMemo(() => clients(token), [token]);
  const cache = useQueryClient();
  const profile = useQuery({ queryKey: ["profile", userId], queryFn: async ({ signal }) => {
    const result = await api.core.GET("/api/core/v1/me/profile", { signal });
    if (!result.data) throw new Error("error");
    return result.data;
  } });
  const [draft, setDraft] = useState<Contact | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const current = draft ?? (profile.data ? { contactEmail: profile.data.contactEmail, phone: profile.data.phone } : null);
  const save = useMutation({ mutationFn: async (body: Partial<Contact>) => {
    const result = await api.core.PATCH("/api/core/v1/me/profile", { body });
    if (!result.data) throw new Error(errorKey(result.response.status));
    return result.data;
  }, onSuccess: (data) => { cache.setQueryData(["profile", userId], data); setDraft(null); } });
  function onSubmit(event: FormEvent) {
    event.preventDefault();
    if (!current || !profile.data) return;
    const errors = contactErrors(current);
    setProblems(errors);
    if (errors.length) return;
    const changes = contactChanges({ contactEmail: profile.data.contactEmail, phone: profile.data.phone }, current);
    if (Object.keys(changes).length === 0) { setProblems(["profileUnchanged"]); return; }
    save.mutate(changes);
  }
  return <section className="card" aria-labelledby="profile-title"><h2 id="profile-title">{t("profile")}</h2>
    {profile.isPending && <p role="status">{t("loading")}</p>}
    {profile.isError && <p role="alert">{t("stale")}</p>}
    {profile.data && current && <>
      <dl className="readonly">
        <dt>{t("profileEmail")}</dt><dd data-testid="profile-email">{profile.data.email}</dd>
        <dt>{t("profileName")}</dt><dd data-testid="profile-name">{profile.data.fullName}</dd>
      </dl>
      <p className="muted">{t("profileReadOnly")}</p>
      <form onSubmit={onSubmit} noValidate>
        <label>{t("contactEmail")}<input type="email" autoComplete="email" value={current.contactEmail}
          onChange={(e) => { setDraft({ ...current, contactEmail: e.target.value }); save.reset(); }}
          {...invalid(problems.includes("profileEmailInvalid"), "profile-profileEmailInvalid")} /></label>
        <label>{t("phone")}<input type="tel" autoComplete="tel" maxLength={32} value={current.phone}
          onChange={(e) => { setDraft({ ...current, phone: e.target.value }); save.reset(); }}
          {...invalid(problems.includes("profilePhoneInvalid"), "profile-profilePhoneInvalid")} /></label>
        {problems.map((key) => <p key={key} id={`profile-${key}`} role={key === "profileUnchanged" ? "status" : "alert"}>{t(key)}</p>)}
        {save.isError && <p role="alert">{t(messageKey(save.error, en))}</p>}
        {save.isSuccess && <p role="status">{t("profileSaved")}</p>}
        <button disabled={save.isPending}>{t(save.isPending ? "saving" : "saveProfile")}</button>
      </form>
      <DeleteAccount token={token} onDeleted={onDeleted} />
    </>}
  </section>;
}

// FR-023 / NFR-056 / A-09: delete my own account, confirmed with my password, after a clear warning.
function DeleteAccount({ token, onDeleted }: { token: string; onDeleted: () => void }) {
  const { t } = useTranslation();
  const api = useMemo(() => clients(token), [token]);
  const [open, setOpen] = useState(false);
  const [password, setPassword] = useState("");
  const [understood, setUnderstood] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const remove = useMutation({ mutationFn: async () => {
    const result = await api.core.DELETE("/api/core/v1/me/account", { body: { password } });
    const key = deletionResultKey(result.response.status);
    if (key !== "accountDeleted") throw new Error(key);
  }, onSuccess: onDeleted });
  function onSubmit(event: FormEvent) {
    event.preventDefault();
    const found = deletionProblems(password, understood);
    setProblems(found);
    if (!found.length) remove.mutate();
  }
  if (!open) return <button className="danger" onClick={() => setOpen(true)}>{t("deleteAccount")}</button>;
  return <form className="danger-zone" onSubmit={onSubmit} noValidate aria-labelledby="delete-title">
    <h3 id="delete-title">{t("deleteAccount")}</h3>
    <p>{t("deleteRemoved")}</p>
    <p>{t("deleteKept")}</p>
    <label>{t("deletePassword")}<input type="password" autoComplete="current-password" value={password}
      onChange={(e) => { setPassword(e.target.value); remove.reset(); }}
      {...invalid(problems.includes("deletePasswordRequired") || remove.isError,
        ...(problems.includes("deletePasswordRequired") ? ["delete-deletePasswordRequired"] : []), ...(remove.isError ? ["delete-error"] : []))} /></label>
    <label className="check"><input type="checkbox" checked={understood} onChange={(e) => setUnderstood(e.target.checked)}
      {...invalid(problems.includes("deleteConfirmRequired"), "delete-deleteConfirmRequired")} />{t("deleteUnderstood")}</label>
    {problems.map((key) => <p key={key} id={`delete-${key}`} role="alert">{t(key)}</p>)}
    {remove.isError && <p role="alert" id="delete-error">{t(remove.error.message)}</p>}
    <button className="danger" disabled={remove.isPending}>{t(remove.isPending ? "deleting" : "deleteConfirm")}</button>
    <button type="button" className="secondary" onClick={() => { setOpen(false); setPassword(""); setUnderstood(false); setProblems([]); remove.reset(); }}>{t("cancel")}</button>
  </form>;
}

function Passenger({ session, signOut, onDeleted }: { session: Session; signOut: () => Promise<void>; onDeleted: () => void }) {
  const { t } = useTranslation();
  const api = useMemo(() => clients(session.accessToken), [session.accessToken]);
  const cache = useQueryClient();
  const intent = useRef<{ ticketId: string; key: string } | null>(null);
  const catalogue = useQuery({ queryKey: ["catalogue"], queryFn: async ({ signal }) => {
    const result = await api.ticketing.GET("/api/ticketing/v1/ticket-types", { signal });
    if (!result.data) throw new Error("error");
    return result.data.results;
  } });
  const tickets = useQuery({ queryKey: ["tickets", session.user.id], queryFn: async ({ signal }) => {
    const result = await api.ticketing.GET("/api/ticketing/v1/tickets", { signal });
    if (!result.data) throw new Error("error");
    return result.data.results;
  } });
  // FR-034: every ticket, usable first and newest first, in a scroll box.
  const orderedTickets = useMemo(() => orderTickets(tickets.data ?? []), [tickets.data]);
  const inbox = useQuery({ queryKey: ["inbox", session.user.id], refetchInterval: 1000, queryFn: async ({ signal }) => {
    const result = await api.notification.GET("/api/notifications/v1/inbox", { signal });
    if (!result.data) throw new Error("error");
    return result.data;
  } });
  const purchase = useMutation({ mutationFn: async (ticket: { id: string; priceCents: number }) => {
    if (intent.current?.ticketId !== ticket.id) intent.current = { ticketId: ticket.id, key: requestId() };
    const result = await api.ticketing.POST("/api/ticketing/v1/purchases", {
      params: { header: { "Idempotency-Key": intent.current.key } },
      body: { ticketTypeId: ticket.id, expectedPriceCents: ticket.priceCents, paymentMethodToken: "sim_approve" },
    });
    if (!result.data) throw new Error("error");
    if (result.data.status !== "PENDING") intent.current = null;
    return result.data;
  }, onSuccess: () => {
    void cache.invalidateQueries({ queryKey: ["inbox", session.user.id] });
    void cache.invalidateQueries({ queryKey: ["tickets", session.user.id] });
  } });
  return <>
    <div className="session"><p>{t("signedIn", { name: session.user.fullName })}</p><button className="secondary" onClick={() => void signOut()}>{t("logout")}</button></div>
    <Profile token={session.accessToken} userId={session.user.id} onDeleted={onDeleted} />
    <div className="columns"><section className="card"><h2>{t("catalogue")}</h2><p>{t("paymentNote")}</p>
      {catalogue.isPending && <p role="status">{t("loading")}</p>}
      {catalogue.isError && <p role="alert">{t("stale")}</p>}
      {catalogue.data?.length === 0 && <p>{t("emptyCatalogue")}</p>}
      {catalogue.data?.map((ticket) => <article key={ticket.id}><h3>{ticket.name}</h3><p>{ticket.description}</p>
        <p className="price">{t("price", { amount: formatAmount(ticket.priceCents), currency: ticket.currency })}</p>
        <button disabled={purchase.isPending || purchase.data?.status === "PENDING"} onClick={() => purchase.mutate(ticket)}>{t(purchase.isPending ? "buying" : "buy")}</button></article>)}
      {purchase.isError && <p role="alert">{t("error")}</p>}
      {purchase.data && <div role="status"><h3>{t(purchase.data.status === "COMPLETED" ? "purchaseComplete" : purchase.data.status === "PENDING" ? "purchasePending" : "purchaseFailed")}</h3>
        {purchase.data.ticketId && <p>{t("ticketId", { id: purchase.data.ticketId })}</p>}</div>}
    </section><section className="card" aria-labelledby="tickets-title"><h2 id="tickets-title">{t("tickets")}</h2>
      {tickets.isPending && <p role="status">{t("loading")}</p>}
      {tickets.isError && <p role="alert">{t("stale")}</p>}
      {tickets.data?.length === 0 && <p>{t("emptyTickets")}</p>}
      {/* Every ticket in a scroll box, focusable and named so keyboard and screen-reader users can scroll it (axe
          scrollable-region-focusable). The box wraps the <ul>: role="region" on the list itself would orphan its <li>
          items (axe listitem, WCAG 1.3.1). */}
      {orderedTickets.length > 0 && <div className="scroll-list" tabIndex={0} role="region" aria-label={t("allTicketsLabel")}>
      <ul className="tickets">{orderedTickets.map((ticket) => <li key={ticket.id} data-testid="account-ticket"><h3>{ticket.ticketType.name}</h3>
        <p data-testid="ticket-status">{t("ticketStatus", { status: t(`status_${ticket.status}`) })}</p>
        <p className="price" data-testid="ticket-price">{t("price", { amount: formatAmount(ticket.priceCents), currency: ticket.currency })}</p>
        {ticketFacts(ticket).map(([key, params]) => <p key={key}>{key === "validUntil" ? t(key, { date: new Date(params.date) }) : t(key, params)}</p>)}
        {termEntries(ticket.terms).map(([name, value]) => <p key={name} data-testid="ticket-term">{t("term", { name, value })}</p>)}
        <p>{t("issuedAt", { date: new Date(ticket.issuedAt) })}</p>
        <p>{t("ticketNumber")} <code data-testid="ticket-number">{ticket.id}</code></p>
        {ticket.validationHistory.length > 0 && <>
          <h4>{t("validationHistory")}</h4>
          <ul>{ticket.validationHistory.map(({ id, result, reason, decidedAt }) => <li key={id}>
            <p>{t("validationAttempt", { result: t(`validation_${result}`), date: new Date(decidedAt) })}</p>
            {reason && <p>{t("validationReason", { reason })}</p>}
          </li>)}</ul>
        </>}
      </li>)}</ul></div>}
    </section><section className="card" aria-labelledby="inbox-title"><h2 id="inbox-title">{t("inbox")}</h2>
      <button className="secondary" onClick={() => void inbox.refetch()}>{t("refresh")}</button>
      {inbox.isError && <DegradedNotice kind="inbox" />}
      {inbox.isPending && <p role="status">{t("loading")}</p>}
      {inbox.data?.items.length === 0 && <p>{t("emptyInbox")}</p>}
      {/* FR-034: the notifications in the same kind of scroll box; Refresh and the status messages stay outside it. */}
      {!!inbox.data?.items.length && <div className="scroll-list" tabIndex={0} role="region" aria-label={t("allNotificationsLabel")} aria-live="polite">
        {inbox.data.items.map((item) => <article key={item.id}><h3>{item.title}</h3><p>{item.body}</p></article>)}</div>}
    </section></div>
  </>;
}

// FR-024: the current screen lives in the URL hash, so every consultation screen works without an account.
function useView(): View {
  const [view, setView] = useState<View>(() => parseView(window.location.hash));
  useEffect(() => {
    const onChange = () => {
      const next = parseView(window.location.hash);
      // Changing a filter keeps the reader where they are; moving to another screen starts at the top.
      setView((current) => { if (current.name !== next.name || ("id" in next && "id" in current && next.id !== current.id)) window.scrollTo(0, 0); return next; });
    };
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return view;
}

const NAV: [string, View, View["name"][]][] = [
  ["navNetwork", { name: "lines" }, ["lines", "line", "trip"]],
  ["navDepartures", { name: "stops" }, ["stops", "stop"]],
  ["navDisruptions", { name: "disruptions" }, ["disruptions"]],
  ["navAccount", { name: "account" }, ["account"]],
];

function App() {
  const { t } = useTranslation();
  const view = useView();
  const [session, setSession] = useState<Session | null>(null);
  const [deleted, setDeleted] = useState(false);
  // NFR-061 (2.4.2): each screen has its own title, so tabs, history and screen readers name it.
  useEffect(() => {
    const titleKey = { lines: "navNetwork", line: "titleLine", stops: "navDepartures", stop: "titleStop", trip: "titleTrip",
      disruptions: "navDisruptions", account: "navAccount" }[view.name];
    document.title = `${t(titleKey)} · ${t("brand")}`;
  }, [view.name, t]);
  async function signOut() {
    try { if (session) await clients(session.accessToken).core.POST("/api/core/v1/auth/logout"); }
    finally {
      // Only the private account data is dropped; public network data needs no session.
      await queryClient.cancelQueries();
      queryClient.removeQueries({ predicate: ({ queryKey }) => ["catalogue", "tickets", "inbox", "profile"].includes(String(queryKey[0])) });
      setSession(null);
    }
  }
  return <main><header><p className="eyebrow">{t("brand")}</p><h1>{t("intro")}</h1>
    <nav aria-label={t("navLabel")}><ul className="nav">{NAV.map(([key, target, names]) => <li key={key}>
      <a href={viewHash(target)} aria-current={names.includes(view.name) ? "page" : undefined}>{t(key)}</a></li>)}</ul></nav>
  </header>
    {view.name === "lines" && <><p className="muted">{t("publicNote")}</p><SearchBox /><LinesView /></>}
    {view.name === "line" && <LineView key={view.id} id={view.id} />}
    {view.name === "stops" && <StopsView />}
    {view.name === "stop" && <StopView key={view.id} id={view.id} />}
    {view.name === "disruptions" && <DisruptionsView filters={view.filters ?? {}} />}
    {view.name === "trip" && <TripView key={`${view.id}-${view.date ?? ""}`} id={view.id} date={view.date} />}
    {view.name === "account" && (session
      ? <Passenger key={session.user.id} session={session} signOut={signOut} onDeleted={() => { setDeleted(true); void signOut(); }} />
      : <>{deleted && <p role="status" className="card">{t("accountDeleted")}</p>}
        <p className="muted">{t("signInForAccount")}</p><Auth signedIn={(next) => { setDeleted(false); setSession(next); }} /></>)}
    <footer><p>{t("footer")}</p>
      <p>{t("footerDataCredit")} {t("footerNotAffiliated")}{" "}
        <a href={OFFICIAL_PLANNER_URL} rel="noopener noreferrer">{t("footerOfficialPlanner")}</a></p></footer></main>;
}

createRoot(document.getElementById("root")!).render(<QueryClientProvider client={queryClient}><App /></QueryClientProvider>);

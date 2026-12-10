import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import i18n from "i18next";
import { initReactI18next, useTranslation } from "react-i18next";
import { clients, errorKey, requestId, type Session } from "./api/client";
import { messageKey } from "./api/errors";
import en from "./en.json";
import { formatAmount, termEntries, ticketFacts } from "./tickets";
import { parseView, viewHash, type View } from "./consultation";
import { DisruptionsView, LineView, LinesView, SearchBox, StopView, StopsView } from "./ConsultationViews";
import "./style.css";

void i18n.use(initReactI18next).init({ lng: "en", fallbackLng: "en", resources: { en: { translation: en } } });
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });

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
    {register && <label>{t("name")}<input autoComplete="name" required value={name} onChange={(e) => setName(e.target.value)} /></label>}
    <label>{t("email")}<input type="email" autoComplete="email" required value={email} onChange={(e) => setEmail(e.target.value)} /></label>
    <label>{t("password")}<input type="password" autoComplete={register ? "new-password" : "current-password"} required minLength={8} value={password} onChange={(e) => setPassword(e.target.value)} /></label>
    {submit.isError && <p role="alert">{t(messageKey(submit.error, en))}</p>}
    <button disabled={submit.isPending}>{t(submit.isPending ? "busy" : register ? "register" : "login")}</button>
  </form><button className="secondary" onClick={() => { setRegister(!register); submit.reset(); }}>{t(register ? "loginMode" : "registerMode")}</button></section>;
}

function Passenger({ session, signOut }: { session: Session; signOut: () => Promise<void> }) {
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
      <ul className="tickets">{tickets.data?.map((ticket) => <li key={ticket.id} data-testid="account-ticket"><h3>{ticket.ticketType.name}</h3>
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
      </li>)}</ul>
    </section><section className="card" aria-labelledby="inbox-title"><h2 id="inbox-title">{t("inbox")}</h2>
      <button className="secondary" onClick={() => void inbox.refetch()}>{t("refresh")}</button>
      {inbox.isError && <p role="alert">{t("stale")}</p>}
      {inbox.isPending && <p role="status">{t("loading")}</p>}
      {inbox.data?.items.length === 0 && <p>{t("emptyInbox")}</p>}
      <div aria-live="polite">{inbox.data?.items.map((item) => <article key={item.id}><h3>{item.title}</h3><p>{item.body}</p></article>)}</div>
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
  ["navNetwork", { name: "lines" }, ["lines", "line"]],
  ["navDepartures", { name: "stops" }, ["stops", "stop"]],
  ["navDisruptions", { name: "disruptions" }, ["disruptions"]],
  ["navAccount", { name: "account" }, ["account"]],
];

function App() {
  const { t } = useTranslation();
  const view = useView();
  const [session, setSession] = useState<Session | null>(null);
  async function signOut() {
    try { if (session) await clients(session.accessToken).core.POST("/api/core/v1/auth/logout"); }
    finally {
      // Only the private account data is dropped; public network data needs no session.
      await queryClient.cancelQueries();
      queryClient.removeQueries({ predicate: ({ queryKey }) => ["catalogue", "tickets", "inbox"].includes(String(queryKey[0])) });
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
    {view.name === "account" && (session
      ? <Passenger key={session.user.id} session={session} signOut={signOut} />
      : <><p className="muted">{t("signInForAccount")}</p><Auth signedIn={setSession} /></>)}
    <footer>{t("footer")}</footer></main>;
}

createRoot(document.getElementById("root")!).render(<QueryClientProvider client={queryClient}><App /></QueryClientProvider>);

// FR-024 (MET-23): public consultation screens. Only public core routes; no token is sent or needed.
import { useMemo, useState, type FormEvent } from "react";
import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { clients } from "./api/client";
import type { components } from "./api/generated/core";
import { DegradedNotice } from "./DegradedNotice";
import { ConsultationUnavailable, RECOVERY_POLL_MS, cacheKey, consult, type Consulted, type Live } from "./degraded";
import { crowdingKey, defaultWindow, departureState, disruptionQuery, localDate, parseView, searchResults, viewHash, type DepartureWindow, type DisruptionFilters } from "./consultation";

type Summary = components["schemas"]["NetworkDisruptionSummary"];
const api = () => clients();

// NFR-023 / NFR-024: a public consultation query. A network error, timeout or 5xx falls back to the copy this browser
// saved on its last success (savedAt set); while that copy shows, the live source is tried again every 30 s.
type Consultation<T> = Omit<UseQueryResult<Consulted<T>>, "data"> & { data: T | undefined; savedAt?: number };

function useConsult<T>(queryKey: readonly unknown[], run: (signal: AbortSignal) => Promise<Consulted<T>>, enabled = true): Consultation<T> {
  const query = useQuery({
    queryKey, enabled, queryFn: ({ signal }) => run(signal),
    refetchInterval: (q) => (q.state.data?.savedAt !== undefined || q.state.error instanceof ConsultationUnavailable ? RECOVERY_POLL_MS : false),
  });
  return { ...query, data: query.data?.data, savedAt: query.data?.savedAt };
}

// One public core route: its answer is saved, and replaced by the saved copy only when core is unreachable.
function live<T>(path: string, query: Record<string, unknown> | undefined, load: () => Promise<{ data?: T; response: Response }>,
  failure?: (status: number) => string): Promise<Consulted<T>> {
  return consult(cacheKey(path, query), async (): Promise<Live<T>> => {
    const result = await load();
    return { data: result.data, status: result.response.status };
  }, { failure });
}

function Status({ of, empty, emptyKey }: { of: Consultation<unknown>; empty: boolean; emptyKey: string }) {
  const { t } = useTranslation();
  if (of.isPending) return <p role="status">{t("loading")}</p>;
  if (of.isError) {
    return of.error instanceof ConsultationUnavailable
      ? <DegradedNotice kind="unavailable" onRetry={() => void of.refetch()} />
      : <p role="alert">{t("consultError")}</p>;
  }
  return <>
    {of.savedAt !== undefined && <DegradedNotice kind="saved" savedAt={of.savedAt} onRetry={() => void of.refetch()} />}
    {empty ? <p>{t(emptyKey)}</p> : null}
  </>;
}

// FR-010/FR-012: disruptions the API attaches to a line, stop or departure, marked where they apply.
function Marks({ disruptions }: { disruptions: Summary[] }) {
  const { t } = useTranslation();
  if (disruptions.length === 0) return null;
  return <p className="badge" data-testid="disruption-mark">{t("disrupted", { titles: disruptions.map((d) => d.title).join("; ") })}</p>;
}

export function LinesView() {
  const { t } = useTranslation();
  const lines = useConsult(["lines"], (signal) => live("/api/core/v1/lines", { limit: 200 }, async () => {
    const result = await api().core.GET("/api/core/v1/lines", { params: { query: { limit: 200 } }, signal });
    return { data: result.data?.results, response: result.response };
  }));
  return <section className="card" aria-labelledby="lines-title"><h2 id="lines-title">{t("lines")}</h2>
    <Status of={lines} empty={lines.data?.length === 0} emptyKey="noLines" />
    <ul className="plain">{lines.data?.map((line) => <li key={line.id}>
      <a className="row-link" href={viewHash({ name: "line", id: line.id })}><strong>{line.code}</strong> {line.name}</a></li>)}</ul>
  </section>;
}

export function LineView({ id }: { id: string }) {
  const { t } = useTranslation();
  const line = useConsult(["line", id], (signal) => live(`/api/core/v1/lines/${id}/stops`, undefined, () =>
    api().core.GET("/api/core/v1/lines/{line_id}/stops", { params: { path: { line_id: id } }, signal })));
  return <section className="card" aria-labelledby="line-title">
    <a href={viewHash({ name: "lines" })}>{t("backToLines")}</a>
    <h2 id="line-title">{line.data ? t("lineTitle", { code: line.data.lineCode, name: line.data.lineName }) : t("lines")}</h2>
    <Status of={line} empty={line.data?.patterns.length === 0} emptyKey="noStops" />
    {line.data && <Marks disruptions={line.data.disruptions} />}
    <LineTrips id={id} />
    {line.data?.patterns.map((pattern) => <div key={pattern.id}>
      <h3>{t("direction", { label: pattern.directionLabel })}</h3>
      <ol className="stops">{pattern.stops.map((stop) => <li key={`${pattern.id}-${stop.position}`}>
        <a className="row-link" href={viewHash({ name: "stop", id: stop.stopId })}>{stop.name} <span className="muted">{stop.code}</span></a>
        <Marks disruptions={stop.disruptions} />
      </li>)}</ol>
    </div>)}
  </section>;
}

export function StopsView() {
  const { t } = useTranslation();
  const [filter, setFilter] = useState("");
  const stops = useConsult(["stops"], (signal) => live("/api/core/v1/stops", { limit: 200 }, async () => {
    const result = await api().core.GET("/api/core/v1/stops", { params: { query: { limit: 200 } }, signal });
    return { data: result.data?.results, response: result.response };
  }));
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return (stops.data ?? []).filter((stop) => !needle || `${stop.name} ${stop.code}`.toLowerCase().includes(needle));
  }, [stops.data, filter]);
  return <section className="card" aria-labelledby="stops-title"><h2 id="stops-title">{t("stops")}</h2>
    <label>{t("findStop")}<input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
    <Status of={stops} empty={!!stops.data && shown.length === 0} emptyKey="noStops" />
    <ul className="plain">{shown.map((stop) => <li key={stop.id}>
      <a className="row-link" href={viewHash({ name: "stop", id: stop.id })}>{stop.name} <span className="muted">{stop.code}</span></a>
      <Marks disruptions={stop.disruptions} />
    </li>)}</ul>
  </section>;
}

export function StopView({ id }: { id: string }) {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<DepartureWindow>(() => defaultWindow(new Date()));
  const [shown, setShown] = useState<DepartureWindow>(draft);
  const stop = useConsult(["stop-lines", id], (signal) => live(`/api/core/v1/stops/${id}/lines`, undefined, () =>
    api().core.GET("/api/core/v1/stops/{stop_id}/lines", { params: { path: { stop_id: id } }, signal })));
  const board = useConsult(["departures", id, shown], (signal) => live(`/api/core/v1/stops/${id}/departures`, shown, () =>
    api().core.GET("/api/core/v1/stops/{stop_id}/departures", { params: { path: { stop_id: id }, query: shown }, signal })));
  function onSubmit(event: FormEvent) { event.preventDefault(); setShown(draft); }
  return <div className="columns">
    <section className="card" aria-labelledby="stop-title">
      <a href={viewHash({ name: "stops" })}>{t("backToStops")}</a>
      <h2 id="stop-title">{stop.data ? t("stopTitle", { name: stop.data.stopName, code: stop.data.stopCode }) : t("stops")}</h2>
      {stop.data && <Marks disruptions={stop.data.disruptions} />}
      <h3>{t("servingLines")}</h3>
      <Status of={stop} empty={stop.data?.lines.length === 0} emptyKey="noServingLines" />
      <ul className="plain">{stop.data?.lines.map((line) => <li key={line.id}>
        <a className="row-link" href={viewHash({ name: "line", id: line.id })}><strong>{line.code}</strong> {line.name}</a>
        <p className="muted">{t("directions", { list: line.directions.join(", ") })}</p>
        <Marks disruptions={line.disruptions} />
      </li>)}</ul>
    </section>
    <section className="card" aria-labelledby="departures-title"><h2 id="departures-title">{t("departures")}</h2>
      <form className="window" onSubmit={onSubmit}>
        <label>{t("serviceDate")}<input type="date" required value={draft.serviceDate} onChange={(e) => setDraft({ ...draft, serviceDate: e.target.value })} /></label>
        <label>{t("fromTime")}<input type="time" required value={draft.fromTime} onChange={(e) => setDraft({ ...draft, fromTime: e.target.value })} /></label>
        <label>{t("toTime")}<input type="time" required value={draft.toTime} onChange={(e) => setDraft({ ...draft, toTime: e.target.value })} /></label>
        <button>{t("showDepartures")}</button>
      </form>
      <Status of={board} empty={board.data?.departures.length === 0} emptyKey="noDepartures" />
      <ul className="board" aria-live="polite">{board.data?.departures.map((item) => {
        const state = departureState(item);
        return <li key={`${item.tripId}-${item.stopPosition}`} data-testid="departure" data-status={item.operationalStatus}>
          <p className="time">{t("departureAt", { date: new Date(item.scheduledDepartureAt) })}</p>
          <p>{t("towards", { line: item.lineCode, direction: item.directionLabel })}</p>
          <a className="row-link" href={viewHash({ name: "trip", id: item.tripId, date: shown.serviceDate })}>{t("openTrip")}</a>
          <p className={`status status-${item.operationalStatus.toLowerCase()}`}>{t(state.key, { count: state.count })}</p>
          {item.operationalStatus === "DELAYED" && item.expectedDepartureAt && <p>{t("expectedAt", { date: new Date(item.expectedDepartureAt) })}</p>}
          <Marks disruptions={item.disruptions} />
        </li>;
      })}</ul>
    </section>
  </div>;
}

// FR-008: one search box finds lines and stops by name or code; each result says what it is.
export function SearchBox() {
  const { t } = useTranslation();
  const [draft, setDraft] = useState("");
  const [term, setTerm] = useState("");
  const results = useConsult(["search", term], async (signal) => {
    const query = { q: term, limit: 20 };
    const [lines, stops] = await Promise.all([
      live("/api/core/v1/lines", query, async () => {
        const result = await api().core.GET("/api/core/v1/lines", { params: { query }, signal });
        return { data: result.data?.results, response: result.response };
      }),
      live("/api/core/v1/stops", query, async () => {
        const result = await api().core.GET("/api/core/v1/stops", { params: { query }, signal });
        return { data: result.data?.results, response: result.response };
      }),
    ]);
    return { data: searchResults(lines.data, stops.data), savedAt: lines.savedAt ?? stops.savedAt };
  }, term.length >= 2);
  function onSubmit(event: FormEvent) { event.preventDefault(); setTerm(draft.trim()); }
  return <section className="card" aria-labelledby="search-title"><h2 id="search-title">{t("search")}</h2>
    <form className="search" role="search" onSubmit={onSubmit}>
      <label>{t("searchLabel")}<input type="search" minLength={2} maxLength={100} required value={draft} onChange={(e) => setDraft(e.target.value)} /></label>
      <button>{t("searchButton")}</button>
    </form>
    {term.length >= 2 && <Status of={results} empty={results.data?.length === 0} emptyKey="noMatches" />}
    <ul className="plain" aria-live="polite">{results.data?.map((item) => <li key={`${item.type}-${item.id}`} data-testid="search-result" data-type={item.type}>
      <a className="row-link" href={item.href}><span className={`kind kind-${item.type}`}>{t(`type_${item.type}`)}</span> <strong>{item.code}</strong> {item.name}</a>
    </li>)}</ul>
  </section>;
}

// FR-014: active (or planned) disruptions, narrowed by line, stop and a period of local days; the filters live in
// the address, so a filtered list can be shared, and every filter narrows the others (match=all).
export function DisruptionsView({ filters }: { filters: DisruptionFilters }) {
  const { t } = useTranslation();
  const lines = useConsult(["lines"], (signal) => live("/api/core/v1/lines", { limit: 200 }, async () => {
    const result = await api().core.GET("/api/core/v1/lines", { params: { query: { limit: 200 } }, signal });
    return { data: result.data?.results, response: result.response };
  }));
  const stops = useConsult(["stops"], (signal) => live("/api/core/v1/stops", { limit: 200 }, async () => {
    const result = await api().core.GET("/api/core/v1/stops", { params: { query: { limit: 200 } }, signal });
    return { data: result.data?.results, response: result.response };
  }));
  const list = useConsult(["disruptions", filters], (signal) => live("/api/core/v1/disruptions", disruptionQuery(filters), async () => {
    const result = await api().core.GET("/api/core/v1/disruptions", { params: { query: disruptionQuery(filters) }, signal });
    return { data: result.data?.results, response: result.response };
  }));
  // Each change starts from the address, not from this render's props: two quick changes (status, then a date)
  // must not lose the first one before the view re-renders.
  function set(key: keyof DisruptionFilters, value: string) {
    const current = parseView(window.location.hash);
    const base = current.name === "disruptions" ? (current.filters ?? {}) : {};
    window.location.hash = viewHash({ name: "disruptions", filters: { ...base, [key]: value || undefined } });
  }
  const filtered = Object.keys(filters).length > 0;
  return <section className="card" aria-labelledby="disruptions-title"><h2 id="disruptions-title">{t("disruptions")}</h2>
    <form className="filters" onSubmit={(e) => e.preventDefault()}>
      <label>{t("disruptionStatus")}<select aria-label={t("disruptionStatus")} value={filters.status ?? "ACTIVE"} onChange={(e) => set("status", e.target.value === "ACTIVE" ? "" : e.target.value)}>
        <option value="ACTIVE">{t("dstatus_ACTIVE")}</option><option value="PLANNED">{t("dstatus_PLANNED")}</option>
      </select></label>
      <label>{t("filterLine")}<select aria-label={t("filterLine")} value={filters.line ?? ""} onChange={(e) => set("line", e.target.value)}>
        <option value="">{t("anyLine")}</option>
        {lines.data?.map((line) => <option key={line.id} value={line.id}>{line.code} · {line.name}</option>)}
      </select></label>
      <label>{t("filterStop")}<select aria-label={t("filterStop")} value={filters.stop ?? ""} onChange={(e) => set("stop", e.target.value)}>
        <option value="">{t("anyStop")}</option>
        {stops.data?.map((stop) => <option key={stop.id} value={stop.id}>{stop.name} ({stop.code})</option>)}
      </select></label>
      <label>{t("filterFrom")}<input type="date" value={filters.from ?? ""} onChange={(e) => set("from", e.target.value)} /></label>
      <label>{t("filterTo")}<input type="date" value={filters.to ?? ""} onChange={(e) => set("to", e.target.value)} /></label>
      {filtered && <a className="reset" href={viewHash({ name: "disruptions" })}>{t("resetFilters")}</a>}
    </form>
    <Status of={list} empty={list.data?.length === 0} emptyKey={filtered ? "noFilteredDisruptions" : "noDisruptions"} />
    {list.data?.map((item) => <article key={item.id} data-testid="disruption">      <h3>{item.title}</h3>
      <p className="muted">{t("disruptionMeta", { type: t(`dtype_${item.type}`), status: t(`dstatus_${item.status}`) })}</p>
      <p>{item.effectiveTo ? t("periodTo", { from: new Date(item.effectiveFrom), to: new Date(item.effectiveTo) }) : t("period", { from: new Date(item.effectiveFrom) })}</p>
      {item.delayMinutes !== null && <p>{t("delayOf", { count: item.delayMinutes })}</p>}
      {item.description && <p>{item.description}</p>}
      {item.scope.lines.length > 0 && <p>{t("affectedLines")} {item.scope.lines.map((line, i) => <span key={line.id}>{i > 0 && ", "}<a href={viewHash({ name: "line", id: line.id })}>{line.code}</a></span>)}</p>}
      {item.scope.stops.length > 0 && <p>{t("affectedStops")} {item.scope.stops.map((stop, i) => <span key={stop.id}>{i > 0 && ", "}<a href={viewHash({ name: "stop", id: stop.id })}>{stop.name}</a></span>)}</p>}
      {item.scope.tripIds.length > 0 && <p>{t("affectedTrips", { count: item.scope.tripIds.length })}</p>}
      {item.scope.lines.length === 0 && item.scope.stops.length === 0 && item.scope.tripIds.length === 0 && <p>{t("wholeNetwork")}</p>}
    </article>)}
  </section>;
}

// FR-009: today's trips of a line (published schedule), each linking to its trip screen.
function LineTrips({ id }: { id: string }) {
  const { t } = useTranslation();
  const serviceDate = localDate(new Date());
  const schedule = useConsult(["line-schedule", id, serviceDate], (signal) => live(`/api/core/v1/lines/${id}/schedule`, { serviceDate }, () =>
    api().core.GET("/api/core/v1/lines/{line_id}/schedule", { params: { path: { line_id: id }, query: { serviceDate } }, signal })));
  return <>
    <h3>{t("tripsToday")}</h3>
    <Status of={schedule} empty={schedule.data?.trips.length === 0} emptyKey="noTripsToday" />
    <ul className="plain">{schedule.data?.trips.map((trip) => <li key={trip.id} data-testid="line-trip">
      <a className="row-link" href={viewHash({ name: "trip", id: trip.id, date: serviceDate })}>
        <strong>{trip.startTime.slice(0, 5)}</strong> {trip.publicIdentifier} · {trip.directionLabel}
      </a>
      <span className={`status status-${trip.operationalStatus.toLowerCase()}`}> {t(departureState(trip).key, { count: departureState(trip).count })}</span>
    </li>)}</ul>
  </>;
}

// FR-009: one scheduled trip on a service date. Times, status and disruptions come from core; the crowding is a
// coarse historical estimate from occupancy (A-11). If occupancy fails, the trip still shows (NFR-024).
export function TripView({ id, date }: { id: string; date?: string }) {
  const { t } = useTranslation();
  const serviceDate = date ?? localDate(new Date());
  const trip = useConsult(["trip", id, serviceDate], (signal) => live(`/api/core/v1/trips/${id}`, { serviceDate }, () =>
    api().core.GET("/api/core/v1/trips/{trip_id}", { params: { path: { trip_id: id }, query: { serviceDate } }, signal }),
    (status) => (status === 404 ? "tripNotFound" : "consultError")));
  const crowding = useQuery({ queryKey: ["crowding", id, serviceDate], queryFn: async ({ signal }) => {
    const result = await api().occupancy.GET("/api/occupancy/v1/trips/{trip_id}/expected-crowding", { params: { path: { trip_id: id }, query: { serviceDate } }, signal });
    if (!result.data) throw new Error("crowdingUnavailable");
    return result.data;
  } });
  if (trip.isPending) return <section className="card"><p role="status">{t("loading")}</p></section>;
  if (trip.isError) {
    return <section className="card">{trip.error instanceof ConsultationUnavailable
      ? <DegradedNotice kind="unavailable" onRetry={() => void trip.refetch()} />
      : <p role="alert">{t(trip.error?.message === "tripNotFound" ? "tripNotFound" : "consultError")}</p>}</section>;
  }
  const data = trip.data!;
  const state = departureState(data);
  const crowdingText = crowding.isPending ? "loading" : crowdingKey(crowding.isError ? "error" : crowding.data);
  return <div className="columns">
    <section className="card" aria-labelledby="trip-title">
      {trip.savedAt !== undefined && <DegradedNotice kind="saved" savedAt={trip.savedAt} onRetry={() => void trip.refetch()} />}
      <a href={viewHash({ name: "line", id: data.lineId })}>{t("tripLine", { code: data.lineCode, name: data.lineName })}</a>
      <h2 id="trip-title">{t("tripTitle", { trip: data.publicIdentifier })}</h2>
      <p>{t("tripDirection", { label: data.directionLabel })}</p>
      <p className="muted">{t("tripDate", { date: data.serviceDate })}</p>
      <p className={`status status-${data.operationalStatus.toLowerCase()}`} data-testid="trip-status">{t(state.key, { count: state.count })}</p>
      <Marks disruptions={data.disruptions} />
      <div className="crowding" data-testid="trip-crowding">
        <h3>{t("crowdingTitle")}</h3>
        {crowding.isError
          ? <DegradedNotice kind="crowding" />
          : <p className={`badge crowding-${crowding.data?.expectedCrowding?.toLowerCase() ?? "none"}`}>{t(crowdingText)}</p>}
        {crowding.data && ["LOW", "MEDIUM", "HIGH"].includes(crowding.data.expectedCrowding) && <p className="muted">{t("crowdingNote")}</p>}
      </div>
    </section>
    <section className="card" aria-labelledby="trip-stops-title"><h2 id="trip-stops-title">{t("stopTimes")}</h2>
      <ol className="stops">{data.stopTimes.map((stop) => <li key={stop.id} data-testid="trip-stop">
        <a className="row-link" href={viewHash({ name: "stop", id: stop.stopId })}>{stop.stopName} <span className="muted">{stop.stopCode}</span></a>
        <p className="time">{t("departureAt", { date: new Date(stop.scheduledDepartureAt) })}</p>
        {data.operationalStatus === "DELAYED" && stop.expectedDepartureAt && <p>{t("expectedAt", { date: new Date(stop.expectedDepartureAt) })}</p>}
      </li>)}</ol>
    </section>
  </div>;
}

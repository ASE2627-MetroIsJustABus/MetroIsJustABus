// FR-024 (MET-23): public consultation screens. Only public core routes; no token is sent or needed.
import { useMemo, useState, type FormEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { clients } from "./api/client";
import type { components } from "./api/generated/core";
import { defaultWindow, departureState, viewHash, type DepartureWindow } from "./consultation";

type Summary = components["schemas"]["NetworkDisruptionSummary"];
const api = () => clients();

function Status({ pending, error, empty, emptyKey }: { pending: boolean; error: boolean; empty: boolean; emptyKey: string }) {
  const { t } = useTranslation();
  if (pending) return <p role="status">{t("loading")}</p>;
  if (error) return <p role="alert">{t("consultError")}</p>;
  return empty ? <p>{t(emptyKey)}</p> : null;
}

// FR-010/FR-012: disruptions the API attaches to a line, stop or departure, marked where they apply.
function Marks({ disruptions }: { disruptions: Summary[] }) {
  const { t } = useTranslation();
  if (disruptions.length === 0) return null;
  return <p className="badge" data-testid="disruption-mark">{t("disrupted", { titles: disruptions.map((d) => d.title).join("; ") })}</p>;
}

export function LinesView() {
  const { t } = useTranslation();
  const lines = useQuery({ queryKey: ["lines"], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/lines", { params: { query: { limit: 200 } }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data.results;
  } });
  return <section className="card" aria-labelledby="lines-title"><h2 id="lines-title">{t("lines")}</h2>
    <Status pending={lines.isPending} error={lines.isError} empty={lines.data?.length === 0} emptyKey="noLines" />
    <ul className="plain">{lines.data?.map((line) => <li key={line.id}>
      <a className="row-link" href={viewHash({ name: "line", id: line.id })}><strong>{line.code}</strong> {line.name}</a></li>)}</ul>
  </section>;
}

export function LineView({ id }: { id: string }) {
  const { t } = useTranslation();
  const line = useQuery({ queryKey: ["line", id], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/lines/{line_id}/stops", { params: { path: { line_id: id } }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data;
  } });
  return <section className="card" aria-labelledby="line-title">
    <a href={viewHash({ name: "lines" })}>{t("backToLines")}</a>
    <h2 id="line-title">{line.data ? t("lineTitle", { code: line.data.lineCode, name: line.data.lineName }) : t("lines")}</h2>
    <Status pending={line.isPending} error={line.isError} empty={line.data?.patterns.length === 0} emptyKey="noStops" />
    {line.data && <Marks disruptions={line.data.disruptions} />}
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
  const stops = useQuery({ queryKey: ["stops"], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/stops", { params: { query: { limit: 200 } }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data.results;
  } });
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return (stops.data ?? []).filter((stop) => !needle || `${stop.name} ${stop.code}`.toLowerCase().includes(needle));
  }, [stops.data, filter]);
  return <section className="card" aria-labelledby="stops-title"><h2 id="stops-title">{t("stops")}</h2>
    <label>{t("findStop")}<input type="search" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
    <Status pending={stops.isPending} error={stops.isError} empty={!!stops.data && shown.length === 0} emptyKey="noStops" />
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
  const stop = useQuery({ queryKey: ["stop-lines", id], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/stops/{stop_id}/lines", { params: { path: { stop_id: id } }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data;
  } });
  const board = useQuery({ queryKey: ["departures", id, shown], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/stops/{stop_id}/departures", { params: { path: { stop_id: id }, query: shown }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data;
  } });
  function onSubmit(event: FormEvent) { event.preventDefault(); setShown(draft); }
  return <div className="columns">
    <section className="card" aria-labelledby="stop-title">
      <a href={viewHash({ name: "stops" })}>{t("backToStops")}</a>
      <h2 id="stop-title">{stop.data ? t("stopTitle", { name: stop.data.stopName, code: stop.data.stopCode }) : t("stops")}</h2>
      {stop.data && <Marks disruptions={stop.data.disruptions} />}
      <h3>{t("servingLines")}</h3>
      <Status pending={stop.isPending} error={stop.isError} empty={stop.data?.lines.length === 0} emptyKey="noServingLines" />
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
      <Status pending={board.isPending} error={board.isError} empty={board.data?.departures.length === 0} emptyKey="noDepartures" />
      <ul className="board" aria-live="polite">{board.data?.departures.map((item) => {
        const state = departureState(item);
        return <li key={`${item.tripId}-${item.stopPosition}`} data-testid="departure" data-status={item.operationalStatus}>
          <p className="time">{t("departureAt", { date: new Date(item.scheduledDepartureAt) })}</p>
          <p>{t("towards", { line: item.lineCode, direction: item.directionLabel })}</p>
          <p className={`status status-${item.operationalStatus.toLowerCase()}`}>{t(state.key, { count: state.count })}</p>
          {item.operationalStatus === "DELAYED" && item.expectedDepartureAt && <p>{t("expectedAt", { date: new Date(item.expectedDepartureAt) })}</p>}
          <Marks disruptions={item.disruptions} />
        </li>;
      })}</ul>
    </section>
  </div>;
}

export function DisruptionsView() {
  const { t } = useTranslation();
  const [status, setStatus] = useState<"ACTIVE" | "PLANNED">("ACTIVE");
  const list = useQuery({ queryKey: ["disruptions", status], queryFn: async ({ signal }) => {
    const result = await api().core.GET("/api/core/v1/disruptions", { params: { query: { status, limit: 200 } }, signal });
    if (!result.data) throw new Error("consultError");
    return result.data.results;
  } });
  return <section className="card" aria-labelledby="disruptions-title"><h2 id="disruptions-title">{t("disruptions")}</h2>
    <label>{t("disruptionStatus")}<select value={status} onChange={(e) => setStatus(e.target.value as "ACTIVE" | "PLANNED")}>
      <option value="ACTIVE">{t("dstatus_ACTIVE")}</option><option value="PLANNED">{t("dstatus_PLANNED")}</option>
    </select></label>
    <Status pending={list.isPending} error={list.isError} empty={list.data?.length === 0} emptyKey="noDisruptions" />
    {list.data?.map((item) => <article key={item.id} data-testid="disruption">
      <h3>{item.title}</h3>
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

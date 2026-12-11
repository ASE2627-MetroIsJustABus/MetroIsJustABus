// NFR-024 (MET-100): the one indicator for unavailable or saved information: an icon, a short text from en.json and,
// where it helps, a Retry button. role="status" so screen readers announce it without interrupting.
import { useTranslation } from "react-i18next";
import { degradedKey, type DegradedKind } from "./degraded";

export function DegradedNotice({ kind, savedAt, onRetry }: { kind: DegradedKind; savedAt?: number; onRetry?: () => void }) {
  const { t } = useTranslation();
  return <div className="degraded" role="status" data-testid="degraded-notice" data-kind={kind}>
    <span className="degraded-icon" aria-hidden="true">⚠</span>
    <span className="visually-hidden">{t("degradedLabel")}: </span>
    <span>{t(degradedKey(kind), savedAt === undefined ? {} : { date: new Date(savedAt) })}</span>
    {onRetry && <button type="button" className="secondary" onClick={onRetry}>{t("retry")}</button>}
  </div>;
}

import { formatCount } from "@/analysis/format";
import { KpiCard } from "@/components/dashboard/KpiCard";
import { rateIndicator } from "@/features/access/indicators";
import { describeDataError } from "@/services/data/errors";
import {
  beyondIndicator,
  identifierRow,
  noCarIndicator,
  populationIndicator,
  storesIndicator,
  uprnsIndicator,
  usrnsIndicator,
} from "./indicators";
import { useProfile, type ProfileData } from "./useProfile";

const PROFILE_KPI_LABELS = [
  "Residents",
  "Mapped grocery stores",
  "Supermarkets per 10,000 residents",
  "Residents > 1 km from a supermarket (straight-line)",
  "Households with no car or van",
  "Addressable properties (UPRN)",
  "Streets (USRN)",
];

const NI_IDENTIFIERS_NOTE =
  "OS open identifiers cover Great Britain; Pointer, Northern Ireland's equivalent, is not an open product";

/** Stage 10: the UPRN and USRN cards, optional until the identifiers family is published. */
function IdentifierKpis({ p }: { p: ProfileData }) {
  const c = p.council;
  const labels = ["Addressable properties (UPRN)", "Streets (USRN)"] as const;
  if (!c) return null;
  if (!p.identifiers.listed) {
    return labels.map((label) => (
      <KpiCard
        key={label}
        label={label}
        state="empty"
        emptyText="Data unavailable"
        note="The OS Open Identifiers data refresh has not run yet"
      />
    ));
  }
  if (p.identifiers.error) {
    return labels.map((label) => (
      <KpiCard key={label} label={label} state="error" note={describeDataError(p.identifiers.error)} />
    ));
  }
  const doc = p.identifiers.doc;
  if (!doc) {
    return labels.map((label) => <KpiCard key={label} label={label} state="loading" />);
  }
  const row = identifierRow(doc, c.code);
  if (!row || row.kind === "notCovered") {
    return labels.map((label) => (
      <KpiCard
        key={label}
        label={label}
        state="empty"
        emptyText="Data unavailable"
        note={row ? NI_IDENTIFIERS_NOTE : "Not in this identifiers snapshot"}
      />
    ));
  }
  return (
    <>
      <KpiCard
        label="Addressable properties (UPRN)"
        state="ready"
        indicator={uprnsIndicator(c, doc, row.uprns)}
        detail={`OS Open UPRN · snapshot ${doc.snapshot}`}
      />
      <KpiCard
        label="Streets (USRN)"
        state="ready"
        indicator={usrnsIndicator(c, doc, row.usrns)}
        detail={`OS Open USRN · snapshot ${doc.snapshot}`}
      />
    </>
  );
}

/** Local Authority Profiles KPI cards. Values come only from provenance-complete indicators. */
export function ProfileKpis() {
  const p = useProfile();
  const c = p.council;
  if (p.status !== "ready" || !c || !p.network) {
    const state = p.status === "error" ? "error" : p.status === "ready" ? "empty" : "loading";
    return PROFILE_KPI_LABELS.map((label) => (
      <KpiCard
        key={label}
        label={label}
        state={state}
        emptyText={state === "empty" ? "No council chosen" : undefined}
        note={p.error ? describeDataError(p.error) : p.status === "ready" ? "Choose a council" : undefined}
      />
    ));
  }
  const sup = p.rates.supermarkets;
  const beyond = p.deep.deep?.beyondSupermarket.find((b) => b.thresholdKm === 1) ?? null;
  const car = c.context?.carAvailability ?? null;
  return (
    <>
      <KpiCard
        label="Residents"
        state="ready"
        indicator={populationIndicator(c)}
        detail={`Mid-2025 · ${c.name}`}
      />
      <KpiCard
        label="Mapped grocery stores"
        state="ready"
        indicator={storesIndicator(c, p.network.total)}
        detail={`${formatCount(p.network.byLayer.supermarket)} supermarkets · June 2026`}
      />
      {sup ? (
        <KpiCard
          label="Supermarkets per 10,000 residents"
          state="ready"
          indicator={rateIndicator(
            "supermarkets",
            sup.per10k,
            sup.stores,
            sup.population,
            `${c.name} (${c.nation})`,
          )}
          detail={`${formatCount(sup.stores)} supermarkets · mid-2025 population`}
        />
      ) : (
        <KpiCard label="Supermarkets per 10,000 residents" state="empty" emptyText="Data unavailable" />
      )}
      {beyond ? (
        <KpiCard
          label="Residents > 1 km from a supermarket (straight-line)"
          state="ready"
          indicator={beyondIndicator(c, beyond, "supermarket")}
          detail="Census 2021 small areas · straight-line"
        />
      ) : (
        <KpiCard
          label="Residents > 1 km from a supermarket (straight-line)"
          state={c.deep && p.deep.status === "loading" ? "loading" : "empty"}
          emptyText="Data unavailable"
          note={c.deep ? undefined : "Small areas for the deep profiles only (Belfast, Manchester)"}
        />
      )}
      {car ? (
        <KpiCard
          label="Households with no car or van"
          state="ready"
          indicator={noCarIndicator(c)}
          detail="Census 2021"
        />
      ) : (
        <KpiCard
          label="Households with no car or van"
          state="empty"
          emptyText="Data unavailable"
          note="Scotland's census (2022) is not included"
        />
      )}
      <IdentifierKpis p={p} />
    </>
  );
}

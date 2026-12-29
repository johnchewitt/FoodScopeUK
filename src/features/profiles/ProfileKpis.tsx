import { formatCount } from "@/analysis/format";
import { KpiCard } from "@/components/dashboard/KpiCard";
import { rateIndicator } from "@/features/access/indicators";
import { describeDataError } from "@/services/data/errors";
import {
  beyondIndicator,
  careHomesIndicator,
  floodResidentsIndicator,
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
  "Registered care homes (CQC)",
  "Residents in flood-risk areas (RoFRS)",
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
      <HazardCareKpis p={p} />
    </>
  );
}

const ENGLAND_ONLY_CARE =
  "CQC registers England; the CIW, Care Inspectorate and RQIA registers are not yet onboarded";
const ENGLAND_ONLY_FLOOD = "RoFRS covers England; the NRW, SEPA and DfI Rivers extents are not yet onboarded";

/** Stage 11: care homes (CQC) and flood exposure (EA RoFRS), optional until published. */
function HazardCareKpis({ p }: { p: ProfileData }) {
  const c = p.council;
  if (!c) return null;
  const english = c.nation === "England";

  let care;
  if (!p.care.listed) {
    care = (
      <KpiCard
        label="Registered care homes (CQC)"
        state="empty"
        emptyText="Data unavailable"
        note="The care-register data refresh has not run yet"
      />
    );
  } else if (p.care.error) {
    care = (
      <KpiCard label="Registered care homes (CQC)" state="error" note={describeDataError(p.care.error)} />
    );
  } else if (!p.care.doc) {
    care = <KpiCard label="Registered care homes (CQC)" state="loading" />;
  } else if (!english) {
    care = (
      <KpiCard
        label="Registered care homes (CQC)"
        state="empty"
        emptyText="Data unavailable"
        note={ENGLAND_ONLY_CARE}
      />
    );
  } else {
    const row = p.care.doc.councils.find((r) => r.code === c.code);
    care = row ? (
      <KpiCard
        label="Registered care homes (CQC)"
        state="ready"
        indicator={careHomesIndicator(c, p.care.doc, row.careHomes)}
        detail={`${formatCount(row.beds)} registered beds · edition ${p.care.doc.edition}`}
      />
    ) : (
      <KpiCard
        label="Registered care homes (CQC)"
        state="empty"
        emptyText="Data unavailable"
        note="Not in this register edition"
      />
    );
  }

  let flood;
  if (!p.flood.listed) {
    flood = (
      <KpiCard
        label="Residents in flood-risk areas (RoFRS)"
        state="empty"
        emptyText="Data unavailable"
        note="The flood-extent data refresh has not run yet (gate G22)"
      />
    );
  } else if (p.flood.error) {
    flood = (
      <KpiCard
        label="Residents in flood-risk areas (RoFRS)"
        state="error"
        note={describeDataError(p.flood.error)}
      />
    );
  } else if (!p.flood.doc) {
    flood = <KpiCard label="Residents in flood-risk areas (RoFRS)" state="loading" />;
  } else if (!english) {
    flood = (
      <KpiCard
        label="Residents in flood-risk areas (RoFRS)"
        state="empty"
        emptyText="Data unavailable"
        note={ENGLAND_ONLY_FLOOD}
      />
    );
  } else {
    const row = p.flood.doc.councils.find((r) => r.code === c.code);
    const bands = row ? Object.values(row.bands) : [];
    const population = bands.reduce((sum, b) => sum + (b?.population ?? 0), 0);
    const areas = bands.reduce((sum, b) => sum + (b?.areas ?? 0), 0);
    flood = (
      <KpiCard
        label="Residents in flood-risk areas (RoFRS)"
        state="ready"
        indicator={floodResidentsIndicator(c, p.flood.doc, population, areas)}
        detail={`${formatCount(areas)} small areas · centroid-in-extent · estimated exposure`}
      />
    );
  }

  return (
    <>
      {care}
      {flood}
    </>
  );
}

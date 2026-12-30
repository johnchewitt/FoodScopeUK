import { formatCount } from "@/analysis/format";
import { KpiCard } from "@/components/dashboard/KpiCard";
import { rateIndicator } from "@/features/access/indicators";
import { describeDataError } from "@/services/data/errors";
import { beyondIndicator, noCarIndicator, populationIndicator, storesIndicator } from "./indicators";
import { placeFigures } from "./places";
import { useProfile, type ProfileData } from "./useProfile";

const LABEL = {
  residents: ["Residents", "Residents"],
  stores: ["Mapped grocery stores", "Grocery stores"],
  rate: ["Supermarkets per 10,000 residents", "Supermarkets"],
  beyond: ["Residents > 1 km from a supermarket (straight-line)", "Over 1 km away"],
  car: ["Households with no car or van", "No car or van"],
} as const;

/** Full and visible label of each card while no figures are shown. */
const PROFILE_KPIS: readonly (readonly [string, string])[] = [
  ...Object.values(LABEL),
  ["Registered care homes (CQC)", "Care homes"],
];

/**
 * Place figures (Release 2, Stages 10 and 11). Published figures get a card each; the rest share
 * one card that names them, so that empty cards do not push the figures there are out of view. The
 * "Places, streets and care" section gives the reason for each.
 */
function PlaceKpis({ p }: { p: ProfileData }) {
  if (!p.council) return null;
  const figures = placeFigures(p.council, p);
  const missing = figures.filter((f) => f.state === "unavailable");
  return (
    <>
      {figures.map((f) =>
        f.state === "unavailable" ? null : (
          <KpiCard
            key={f.key}
            label={f.label}
            shortLabel={f.shortLabel}
            state={f.state}
            indicator={f.state === "ready" ? f.indicator : null}
            detail={f.state === "ready" ? f.detail : undefined}
            note={f.state === "error" ? describeDataError(f.error) : undefined}
          />
        ),
      )}
      {missing.length > 0 && (
        <KpiCard
          label={missing.some((f) => f.pending) ? "Not published yet" : "Not available here"}
          state="empty"
          emptyText={missing.length === 1 ? "1 figure" : `${missing.length} figures`}
          note={missing.map((f) => f.shortLabel).join(", ")}
        />
      )}
    </>
  );
}

/** Local Authority Profiles KPI cards. Values come only from provenance-complete indicators. */
export function ProfileKpis() {
  const p = useProfile();
  const c = p.council;
  if (p.status !== "ready" || !c) {
    const state = p.status === "error" ? "error" : p.status === "ready" ? "empty" : "loading";
    return PROFILE_KPIS.map(([label, shortLabel]) => (
      <KpiCard
        key={label}
        label={label}
        shortLabel={shortLabel}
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
      {p.network ? (
        <KpiCard
          label={LABEL.stores[0]}
          shortLabel={LABEL.stores[1]}
          state="ready"
          indicator={storesIndicator(c, p.network.total)}
          detail={`${formatCount(p.network.byLayer.supermarket)} supermarkets · June 2026`}
        />
      ) : (
        // Only this card and the small-area distances need the store file (8.5 MB).
        <KpiCard
          label={LABEL.stores[0]}
          shortLabel={LABEL.stores[1]}
          state={p.stores.error ? "error" : "loading"}
          note={p.stores.error ? describeDataError(p.stores.error) : undefined}
        />
      )}
      {sup ? (
        <KpiCard
          label={LABEL.rate[0]}
          shortLabel={LABEL.rate[1]}
          state="ready"
          indicator={rateIndicator(
            "supermarkets",
            sup.per10k,
            sup.stores,
            sup.population,
            `${c.name} (${c.nation})`,
          )}
          detail={`Per 10,000 residents · ${formatCount(sup.stores)} supermarkets`}
        />
      ) : (
        <KpiCard
          label={LABEL.rate[0]}
          shortLabel={LABEL.rate[1]}
          state="empty"
          emptyText="Data unavailable"
        />
      )}
      {beyond ? (
        <KpiCard
          label={LABEL.beyond[0]}
          shortLabel={LABEL.beyond[1]}
          state="ready"
          indicator={beyondIndicator(c, beyond, "supermarket")}
          detail="Straight-line · Census 2021 small areas"
        />
      ) : (
        <KpiCard
          label={LABEL.beyond[0]}
          shortLabel={LABEL.beyond[1]}
          state={
            c.deep && (p.deep.status === "error" || p.stores.error) ? "error" : c.deep ? "loading" : "empty"
          }
          emptyText="Data unavailable"
          note={c.deep ? undefined : "Small areas for the deep profiles only (Belfast, Manchester)"}
        />
      )}
      {car ? (
        <KpiCard
          label={LABEL.car[0]}
          shortLabel={LABEL.car[1]}
          state="ready"
          indicator={noCarIndicator(c)}
          detail="Census 2021"
        />
      ) : (
        <KpiCard
          label={LABEL.car[0]}
          shortLabel={LABEL.car[1]}
          state="empty"
          emptyText="Data unavailable"
          note="Scotland's census (2022) is not included"
        />
      )}
      <PlaceKpis p={p} />
    </>
  );
}

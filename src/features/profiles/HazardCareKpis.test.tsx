import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "@/app/App";
import { AppProviders } from "@/app/AppProviders";
import { createQueryClient } from "@/app/queryClient";
import { resetAppStore } from "@/state/store";
import { readRepoFile } from "@/test/files";

// The real MapHost loads the ArcGIS SDK (WebGL); the map side is covered by Playwright.
vi.mock("@/components/maps/MapHost", () => ({ default: () => <div data-testid="map-stub" /> }));

const manifestText = readRepoFile("public/data/manifest.json");
const baseFiles: Record<string, string> = {
  "config.json": readRepoFile("public/config.json"),
  ...Object.fromEntries(
    (JSON.parse(manifestText) as { datasets: { path: string }[] }).datasets.map((d) => [
      `data/${d.path}`,
      readRepoFile(`public/data/${d.path}`),
    ]),
  ),
};

// Obviously synthetic fixtures for Manchester (E08000003); other nations stated as not covered.
const FLOOD_PATH = "snapshots/2026-12-29/hazard/flood-exposure.json";
const floodDoc = {
  schemaVersion: 1,
  snapshot: "2026-12-29",
  product: "Risk of Flooding from Rivers and Sea (RoFRS)",
  bandField: "prob_4band",
  bands: ["High", "Low"],
  method: "synthetic fixture",
  totals: { smallAreas: 10, flagged: 3, multiBand: 1, outsideEngland: 0 },
  councils: [
    {
      code: "E08000003",
      bands: { High: { areas: 2, population: 3400 }, Low: { areas: 1, population: 600 } },
    },
  ],
  notCovered: { nations: ["Scotland", "Wales", "Northern Ireland"], reason: "RoFRS covers England." },
};
const CARE_PATH = "snapshots/2026-12-29/establishments/care-homes.json";
const careDoc = {
  schemaVersion: 1,
  snapshot: "2026-12-29",
  register: "CQC care directory with filters",
  edition: "december-2026",
  totals: { careHomes: 12, located: 12, unlocated: 0, outsideEngland: 0, beds: 345 },
  councils: [{ code: "E08000003", careHomes: 12, beds: 345 }],
  notCovered: { nations: ["Scotland", "Wales", "Northern Ireland"], reason: "CQC registers England." },
};

function dataset(id: string, path: string, schemaId: string, title: string, bytes: number) {
  return {
    id,
    title,
    role: "statistical",
    path,
    format: "json",
    schemaId,
    sha256: "0".repeat(64),
    bytes,
    sourceIds: id === "hazard.flood_exposure" ? ["S43"] : ["S44"],
    referencePeriod: "synthetic fixture",
    coverage: "England",
    provenance: "derived",
    licence: "Open Government Licence v3.0",
    attribution: "Synthetic fixture.",
    expectedCadence: "quarterly",
    retrieval: {
      method: "test fixture",
      source: "synthetic",
      retrievedAt: "2026-12-29T12:00:00Z",
      notes: "Obviously synthetic unit-test fixture.",
    },
  };
}

function manifestWithStage11(): string {
  const manifest = JSON.parse(manifestText) as {
    snapshots: Record<string, string>;
    datasets: unknown[];
  };
  manifest.snapshots.hazard = "2026-12-29";
  manifest.snapshots.establishments = "2026-12-29";
  manifest.datasets.push(
    dataset(
      "hazard.flood_exposure",
      FLOOD_PATH,
      "hazard-flood-exposure",
      "Flood exposure (synthetic)",
      JSON.stringify(floodDoc).length,
    ),
    dataset(
      "establishments.care_homes",
      CARE_PATH,
      "establishments-care",
      "Care homes (synthetic)",
      JSON.stringify(careDoc).length,
    ),
  );
  return JSON.stringify(manifest);
}

function stubFetch(files: Record<string, string>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      const key = Object.keys(files).find((k) => url.endsWith(k));
      return key ? new Response(files[key], { status: 200 }) : new Response("not found", { status: 404 });
    }),
  );
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: vi.fn(() => "blob:stores") }));
}

function renderAt(search: string) {
  window.history.replaceState(null, "", `/FoodScopeUK/${search}`);
  return render(
    <AppProviders client={createQueryClient()}>
      <App />
    </AppProviders>,
  );
}

const kpis = () => screen.getByRole("region", { name: /Local Authority Profiles key figures/ });
const kpi = (name: string) => within(kpis()).getByRole("article", { name });

beforeEach(() => {
  resetAppStore();
  Object.defineProperty(window, "innerWidth", { configurable: true, value: 1920 });
});
afterEach(() => vi.unstubAllGlobals());

describe("Profile care and flood KPIs (Release 2, Stage 11)", { timeout: 40_000 }, () => {
  it("says the refreshes have not run while the families are unpublished", async () => {
    stubFetch({ ...baseFiles, "data/manifest.json": manifestText });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(kpi("Registered care homes (CQC)")).toHaveTextContent(/data refresh has not run yet/);
    expect(kpi("Residents in flood-risk areas (RoFRS)")).toHaveTextContent(/gate G22/);
  });

  it("shows care homes, beds and flood exposure once published", async () => {
    stubFetch({
      ...baseFiles,
      "data/manifest.json": manifestWithStage11(),
      [`data/${FLOOD_PATH}`]: JSON.stringify(floodDoc),
      [`data/${CARE_PATH}`]: JSON.stringify(careDoc),
    });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(await within(kpis()).findByText("12", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(kpi("Registered care homes (CQC)")).toHaveTextContent(/345 registered beds/);
    // 3,400 + 600 residents across High and Low, with the method stated beside the figure.
    expect(kpi("Residents in flood-risk areas (RoFRS)")).toHaveTextContent("4,000");
    expect(kpi("Residents in flood-risk areas (RoFRS)")).toHaveTextContent(/estimated exposure/);
  });

  it("states the England-only coverage for the other nations, never zeros (P11)", async () => {
    stubFetch({
      ...baseFiles,
      "data/manifest.json": manifestWithStage11(),
      [`data/${FLOOD_PATH}`]: JSON.stringify(floodDoc),
      [`data/${CARE_PATH}`]: JSON.stringify(careDoc),
    });
    renderAt("?m=profiles&lad=S12000036");
    await within(kpis()).findByText("531,400", {}, { timeout: 20_000 });
    const care = kpi("Registered care homes (CQC)");
    expect(await within(care).findByText("Data unavailable", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(care).toHaveTextContent(/CQC registers England/);
    expect(kpi("Residents in flood-risk areas (RoFRS)")).toHaveTextContent(/RoFRS covers England/);
  });
});

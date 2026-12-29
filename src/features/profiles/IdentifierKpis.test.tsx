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

// Obviously synthetic counts for three published councils; Belfast listed as not covered.
const IDENTIFIERS_PATH = "snapshots/2026-12-29/identifiers/council-identifier-counts.json";
const identifiersDoc = {
  schemaVersion: 1,
  snapshot: "2026-12-29",
  totals: { uprns: 300, uprnsAssigned: 299, uprnsUnassigned: 1, usrnsAssigned: 30 },
  councils: [
    { code: "E08000003", uprns: 123, usrns: 45 },
    { code: "S12000036", uprns: 100, usrns: 10 },
    { code: "W06000015", uprns: 76, usrns: 20 },
  ],
  notCovered: {
    codes: ["N09000003"],
    reason: "OS Open UPRN and USRN cover Great Britain; Northern Ireland's Pointer is not an open product.",
  },
};
const identifiersText = JSON.stringify(identifiersDoc);

function manifestWithIdentifiers(): string {
  const manifest = JSON.parse(manifestText) as {
    snapshots: Record<string, string>;
    datasets: Record<string, unknown>[];
  };
  manifest.snapshots.identifiers = "2026-12-29";
  manifest.datasets.push({
    id: "identifiers.council_counts",
    title: "Addressable locations (UPRN) and streets (USRN) per council (OS Open Identifiers, GB)",
    role: "statistical",
    path: IDENTIFIERS_PATH,
    format: "json",
    schemaId: "identifiers-council-counts",
    sha256: "0".repeat(64),
    bytes: identifiersText.length,
    sourceIds: ["S39", "S40"],
    referencePeriod: "OS Open UPRN and OS Open USRN editions retrieved 2026-12-29",
    coverage: "Great Britain",
    provenance: "derived",
    licence: "Open Government Licence v3.0",
    attribution: "Contains OS data © Crown copyright and database right 2026.",
    expectedCadence: "quarterly",
    retrieval: {
      method: "test fixture",
      source: "synthetic",
      retrievedAt: "2026-12-29T12:00:00Z",
      notes: "Obviously synthetic unit-test fixture.",
    },
  });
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

describe("Profile identifier KPIs (Release 2, Stage 10)", { timeout: 40_000 }, () => {
  it("says the data refresh has not run while the family is unpublished", async () => {
    stubFetch({ ...baseFiles, "data/manifest.json": manifestText });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    const card = kpi("Addressable properties (UPRN)");
    expect(card).toHaveTextContent("Data unavailable");
    expect(card).toHaveTextContent(/data refresh has not run yet/);
    expect(kpi("Streets (USRN)")).toHaveTextContent(/data refresh has not run yet/);
  });

  it("shows UPRN and USRN counts with their snapshot once published", async () => {
    stubFetch({
      ...baseFiles,
      "data/manifest.json": manifestWithIdentifiers(),
      [`data/${IDENTIFIERS_PATH}`]: identifiersText,
    });
    renderAt("?m=profiles&lad=E08000003");
    await within(kpis()).findByText("588,300", {}, { timeout: 20_000 });
    expect(await within(kpis()).findByText("123", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(kpi("Addressable properties (UPRN)")).toHaveTextContent(/OS Open UPRN · snapshot 2026-12-29/);
    expect(kpi("Streets (USRN)")).toHaveTextContent("45");
  });

  it("states the Northern Ireland gap, never zeros (P11)", async () => {
    stubFetch({
      ...baseFiles,
      "data/manifest.json": manifestWithIdentifiers(),
      [`data/${IDENTIFIERS_PATH}`]: identifiersText,
    });
    renderAt("?m=profiles&lad=N09000003");
    await within(kpis()).findByText("351,900", {}, { timeout: 20_000 });
    const card = kpi("Addressable properties (UPRN)");
    expect(await within(card).findByText("Data unavailable", {}, { timeout: 20_000 })).toBeInTheDocument();
    expect(card).toHaveTextContent(/Pointer, Northern Ireland's equivalent, is not an open product/);
    expect(card).not.toHaveTextContent(/^0$/);
  });
});

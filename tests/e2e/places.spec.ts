import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

/**
 * Places, streets and care in Local Authority Profiles (Release 2, Stages 10 and 11; review of 30
 * December 2026) against the published care homes (CQC care directory with filters, 1 December 2026).
 * The expected counts were recounted from the provided file without pipeline or app code
 * (docs/reviews). The county figures use the build of CQC's weekly directory (the fallback, 23
 * December 2026), served in place of the published file.
 */
const COUNTY_BUILD = "tests/fixtures/care-homes-cqc-directory-2026-12-23.json";
const useCountyBuild = (page: Page) =>
  page.route("**/establishments/care-homes.json", (route) => route.fulfill({ path: COUNTY_BUILD }));

const kpis = (page: Page) => page.getByRole("region", { name: /Local Authority Profiles key figures/ });
const insights = (page: Page) => page.getByRole("complementary", { name: "Insights" });
const places = (page: Page) =>
  insights(page).locator("details", { has: page.getByRole("heading", { name: "Places, streets and care" }) });

async function mapReady(page: Page) {
  await expect(page.locator(".map-host[data-map-state]")).toHaveAttribute("data-map-state", "ready", {
    timeout: 45_000,
  });
}
const viewData = (page: Page, key: string) =>
  page
    .locator("arcgis-map")
    .evaluate((el: HTMLArcgisMapElement, k) => el.view.container?.dataset[k] ?? null, key);
const zoom = (page: Page) => page.locator("arcgis-map").evaluate((el: HTMLArcgisMapElement) => el.view.zoom);

test("Great Yarmouth: the district's own care homes and beds", async ({ page }) => {
  await page.goto("./?m=profiles&lad=E07000145");
  await mapReady(page);
  const card = kpis(page).getByRole("article", { name: "Registered care homes (CQC)" });
  await expect(card).toContainText("34", { timeout: 30_000 });
  await expect(card).toContainText("1,009 registered beds");
  await expect(places(page)).toContainText("99.9 per 10,000 residents");
  await expect(places(page)).not.toContainText("Norfolk");
  await expect.poll(() => viewData(page, "accessCounty"), { timeout: 20_000 }).toBe("0");
});

test("only CQC's weekly directory: the county's care homes, its outline on the map, and the whole county in view", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error" && !m.location().url.startsWith("https://static.arcgis.com/fonts/"))
      errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  await useCountyBuild(page);
  await page.goto("./?m=profiles&lad=E07000145");
  await mapReady(page);
  const card = kpis(page).getByRole("article", { name: "Registered care homes (CQC)" });
  await expect(card).toContainText("310", { timeout: 30_000 });
  await expect(card).toContainText("Norfolk county");
  await expect(places(page)).toContainText("there is no separate figure for Great Yarmouth");
  await expect(places(page)).toContainText("Registered beds. The CQC file in use does not record them");

  // Norfolk's other six districts are outlined with dots behind the selected council.
  await expect.poll(() => viewData(page, "accessCounty"), { timeout: 20_000 }).toBe("6");
  const styles = await page.locator("arcgis-map").evaluate((el: HTMLArcgisMapElement) => {
    const layer = el.view.map!.layers.find((l) => l.id === "access-councils") as unknown as {
      renderer: { uniqueValueInfos: { value: string; symbol: { outline: { style: string } } }[] };
    };
    return Object.fromEntries(layer.renderer.uniqueValueInfos.map((i) => [i.value, i.symbol.outline.style]));
  });
  expect(styles.E07000145).toBe("solid");
  expect(styles.E07000148).toBe("short-dot"); // Norwich
  await expect(page.getByText("Rest of Norfolk (care home figures)")).toBeVisible();

  await expect.poll(() => zoom(page), { timeout: 15_000 }).toBeGreaterThan(10);
  await places(page).getByRole("button", { name: "Show Norfolk on the map" }).click();
  await expect.poll(() => zoom(page), { timeout: 15_000 }).toBeLessThan(9.8);
  expect(await zoom(page)).toBeGreaterThan(7.5);
  expect(errors, errors.join("\n")).toEqual([]);
});

test("the council's figures and outline do not wait for the 8.5 MB store file", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((r) => (release = r));
  await page.route("**/local/stores.geojson", async (route) => {
    await held;
    await route.continue();
  });
  await page.goto("./?m=profiles&lad=E08000003");
  await mapReady(page);
  await expect(kpis(page).getByText("588,300")).toBeVisible({ timeout: 30_000 });
  await expect(kpis(page).getByRole("article", { name: "Mapped grocery stores" })).toHaveAttribute(
    "data-state",
    "loading",
  );
  await expect.poll(() => viewData(page, "accessCouncils"), { timeout: 20_000 }).toBe("outlines");
  await expect.poll(() => zoom(page), { timeout: 15_000 }).toBeGreaterThan(10);
  const before = await zoom(page);
  release();
  await expect(kpis(page).getByRole("article", { name: "Mapped grocery stores" })).toContainText("150", {
    timeout: 30_000,
  });
  await expect
    .poll(
      () =>
        page
          .locator("arcgis-map")
          .evaluate((el: HTMLArcgisMapElement) =>
            Boolean(el.view.map!.layers.find((l) => l.id === "access-stores")),
          ),
      { timeout: 20_000 },
    )
    .toBe(true);
  expect(await zoom(page)).toBeCloseTo(before, 3); // the camera does not move again
});

test("a store file that fails leaves the council's other figures in place", async ({ page }) => {
  await page.route("**/local/stores.geojson", (route) => route.fulfill({ status: 503, body: "down" }));
  await page.goto("./?m=profiles&lad=E08000003");
  await expect(kpis(page).getByText("588,300")).toBeVisible({ timeout: 30_000 });
  await expect(insights(page).getByText("The store network could not be loaded")).toBeVisible({
    timeout: 30_000,
  });
  await expect(places(page)).toContainText("86");
});

test("every key figure can be reached with a mouse at 1366 px", async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto("./?m=profiles&lad=E08000003");
  const last = kpis(page).getByRole("article", { name: "Not published yet" });
  await expect(last).toContainText("3 figures", { timeout: 30_000 });
  const more = page.getByRole("button", { name: "More key figures" });
  await expect(more).toBeVisible();
  // The button goes once the last card shows, perhaps between the check and the click on a slow runner.
  await expect(async () => {
    if (await more.isVisible()) await more.click({ timeout: 1_000 });
    await expect(more).toBeHidden({ timeout: 1_000 });
  }).toPass({ timeout: 30_000 });
  await expect(page.getByRole("button", { name: "Previous key figures" })).toBeVisible();
  await expect(page.locator(".kpi-strip")).toBeFocused();
  const [card, panel] = await Promise.all([
    last.boundingBox(),
    page.locator("#insights-panel").boundingBox(),
  ]);
  expect(card!.x + card!.width).toBeLessThanOrEqual(panel!.x + 1);
});

test("comparison: care homes and beds as rates; nations without data stated", async ({ page }) => {
  await page.goto("./?m=profiles&lad=E07000145&cmp=E08000003,N09000003&view=compare");
  const table = page.getByRole("table", { name: "Council comparison" });
  const homes = table.getByRole("row", { name: /^Care homes per 10,000 residents/ });
  await expect(homes).toContainText("34 homes", { timeout: 40_000 });
  await expect(homes).toContainText("3.37");
  await expect(homes).toContainText("1.46");
  await expect(homes).toContainText("Data unavailable");
  const beds = table.getByRole("row", { name: /^Care home beds per 10,000 residents/ });
  await expect(beds).toContainText("99.9");
  await expect(beds).toContainText("37.7");
});

test("comparison with only the weekly directory: the county is named, and there is no beds row", async ({
  page,
}) => {
  await useCountyBuild(page);
  await page.goto("./?m=profiles&lad=E07000145&cmp=E08000003&view=compare");
  const table = page.getByRole("table", { name: "Council comparison" });
  await expect(table.getByRole("row", { name: /^Care homes per 10,000 residents/ })).toContainText(
    "310 homes, whole of Norfolk county",
    { timeout: 40_000 },
  );
  await expect(table.getByRole("row", { name: /^Care home beds/ })).toHaveCount(0);
});

for (const vp of [
  { name: "tablet", width: 820, height: 1180 },
  { name: "phone", width: 390, height: 844 },
]) {
  test(`${vp.name}: the section fits, and axe finds nothing serious`, async ({ page }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await useCountyBuild(page); // the longer of the two versions of the section
    await page.goto("./?m=profiles&lad=E07000145");
    await mapReady(page);
    await page.locator("header button[aria-controls=insights-panel]").click();
    await expect(places(page)).toContainText("310", { timeout: 30_000 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
    const overflow = await places(page).evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow).toBeLessThanOrEqual(0);
    // Each missing figure's reason is a line or two of text, not a column one word wide.
    const reason = places(page).locator(".unavailable__items li").first();
    expect((await reason.boundingBox())!.height).toBeLessThan(90);
    const results = await new AxeBuilder({ page }).exclude("arcgis-map").analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
  });
}

/**
 * Flood exposure (S45). No Environment Agency figures are published yet (gate G22), so the page is
 * given an obviously synthetic document: round numbers, the same for both councils.
 */
async function useSyntheticFlood(page: Page) {
  const count = (areas: number, population: number) => ({ areas, population });
  const exposed = {
    defended: { higher: count(1, 1000), any: count(2, 2000) },
    undefended: { higher: count(3, 3000), any: count(5, 5000) },
  };
  const row = { areas: 10, population: 10000, ...exposed };
  const path = "snapshots/2000-01-01/hazard/flood-exposure.json";
  const doc = {
    schemaVersion: 2,
    snapshot: "2000-01-01",
    product: "Synthetic extents",
    layers: [],
    method: "synthetic",
    totals: { ...row, notNested: { defended: 0, undefended: 0 }, outsideEngland: 0 },
    councils: ["E07000145", "E08000003"].map((code) => ({ code, ...row })),
    notCovered: { nations: [], reason: "synthetic" },
  };
  await page.route(`**/${path}`, (route) => route.fulfill({ json: doc }));
  await page.route("**/data/manifest.json", async (route) => {
    const manifest = await (await route.fetch()).json();
    const like = manifest.datasets.find((d: { id: string }) => d.id === "establishments.care_homes");
    manifest.snapshots.hazard = "2000-01-01";
    manifest.datasets.push({
      ...like,
      id: "hazard.flood_exposure",
      title: "Synthetic flood exposure",
      path,
      schemaId: "hazard-flood-exposure",
      sourceIds: ["S45"],
    });
    await route.fulfill({ json: manifest });
  });
}

for (const vp of [
  { name: "desktop", width: 1920, height: 1080 },
  { name: "phone", width: 390, height: 844 },
]) {
  test(`${vp.name}: flood exposure with defences working and without, side by side and never subtracted`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await useSyntheticFlood(page);
    await page.goto("./?m=profiles&lad=E07000145");
    await mapReady(page);
    if (vp.name === "phone") await page.locator("header button[aria-controls=insights-panel]").click();
    const section = places(page);
    await expect(section).toContainText("Residents exposed to flooding, defences working", {
      timeout: 30_000,
    });
    await expect(section).toContainText("20.0 % of residents. 1,000 of them");
    await expect(section).toContainText("Residents exposed to flooding, without defences");
    await expect(section).toContainText("50.0 % of residents. 3,000 of them");
    await expect(section).not.toContainText("protected");
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBe(0);
    expect(await section.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
    const results = await new AxeBuilder({ page }).exclude("arcgis-map").analyze();
    const serious = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
    expect(serious.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
    if (process.env.SHOTS) {
      await section.getByText("without defences").first().scrollIntoViewIfNeeded();
      await page.screenshot({ path: `${process.env.SHOTS}/flood-${vp.name}.png` });
    }
  });
}

test("comparison: flood exposure in both states, with shares", async ({ page }) => {
  await useSyntheticFlood(page);
  await page.goto("./?m=profiles&lad=E07000145&cmp=E08000003,N09000003&view=compare");
  const table = page.getByRole("table", { name: "Council comparison" });
  const working = table.getByRole("row", { name: /^Residents exposed to flooding, defences working/ });
  await expect(working).toContainText("20.0 % of residents", { timeout: 40_000 });
  await expect(working).toContainText("Data unavailable"); // Belfast
  await expect(
    table.getByRole("row", { name: /^Residents exposed to flooding, without defences/ }),
  ).toContainText("50.0 % of residents");
});

import { expect, test } from "@playwright/test";

test("access, consent, selection, download, and deletion flow", async ({
  page,
}) => {
  let unlocked = false;
  await page.route("**/api/v1/**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const json = (data: unknown, status = 200) =>
      route.fulfill({ status, json: data });
    if (path.endsWith("/access")) {
      unlocked = true;
      return json({ mode: "mock" }, 201);
    }
    if (path.endsWith("/session")) {
      if (route.request().method() === "DELETE") {
        unlocked = false;
        return route.fulfill({ status: 204 });
      }
      return json({ mode: "mock" }, unlocked ? 200 : 401);
    }
    if (path.endsWith("/downloads"))
      return route.fulfill({ contentType: "application/zip", body: "demo" });
    if (route.request().method() === "POST")
      return json({ id: "demo", mode: "mock" }, 201);
    return json({
      id: "demo",
      mode: "mock",
      items: [
        {
          id: "coast",
          title: "The long way round",
          caption: "Day 01",
          filename: "coast.svg",
          kind: "photo",
          timestamps: [],
          preview_url: "/coast.svg",
          download_url: "/coast.svg",
        },
        {
          id: "sunset",
          title: "Last light",
          caption: "Day 03",
          filename: "sunset.svg",
          kind: "photo",
          timestamps: [],
          preview_url: "/coast.svg",
          download_url: "/coast.svg",
        },
      ],
    });
  });
  await page.goto("/");
  await expect(page.getByRole("heading", { name: /Good times/ })).toBeVisible();
  await page.getByRole("button", { name: "Find my memories" }).click();
  await page.getByLabel("Trip access code").fill("private-test-code");
  await page.getByRole("button", { name: "Open our album" }).click();
  const submit = page.getByRole("button", { name: "Show demo memories" });
  await expect(submit).toBeDisabled();
  await page.getByLabel("Upload reference photos").setInputFiles({
    name: "selfie.png",
    mimeType: "image/png",
    buffer: Buffer.from(
      "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jD1sAAAAASUVORK5CYII=",
      "base64",
    ),
  });
  await page.getByRole("checkbox", { name: /I consent/ }).check();
  await submit.click();
  await expect(
    page.getByRole("heading", { name: /Your demo memories/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Download selected" }),
  ).toBeDisabled();
  await page.getByRole("checkbox", { name: "Select all", exact: true }).check();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download selected" }).click();
  expect((await download).suggestedFilename()).toBe("trip-memories-demo.zip");
  await page
    .getByRole("button", { name: "View The long way round", exact: true })
    .click();
  await expect(
    page.getByRole("dialog", { name: "The long way round" }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Privacy & your data" }).click();
  await page
    .getByRole("button", { name: "Delete my session & search data" })
    .click();
  await expect(
    page.getByText("Your session and search records have been deleted.", {
      exact: false,
    }),
  ).toBeVisible();
  await expect(page.getByLabel("Trip access code")).toBeVisible();
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
});

test("API errors are visible and consent cannot be skipped", async ({
  page,
}) => {
  await page.route("**/api/v1/**", (route) => {
    if (new URL(route.request().url()).pathname.endsWith("/info"))
      return route.fulfill({ json: { open_access: false, mode: "real" } });
    return route.fulfill({ status: 401, json: { detail: "Invalid code" } });
  });
  await page.goto("/");
  await page.getByLabel("Trip access code").fill("wrong-code");
  await page.getByRole("button", { name: "Open our album" }).click();
  await expect(
    page.getByRole("alert").filter({ hasText: "Invalid code" }),
  ).toBeVisible();
  await expect(page.getByLabel("Trip access code")).toBeVisible();
});

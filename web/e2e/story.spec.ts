import { readFile } from "node:fs/promises";
import { expect, type Page, test } from "@playwright/test";

const QUESTION = "Why did Orthopaedics waits go up in November?";
const shots = process.env.SHOTS; // a folder to save pictures of each screen in

async function shot(page: Page, name: string) {
  if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
}

async function switchTo(page: Page, user: "analyst" | "reviewer") {
  const address = page.url();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByRole("button", { name: `Sign in as ${user}` }).click();
  await page.goto(address);
}

test("ask, send back with notes, read the new draft, approve and download", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    // Two refusals are part of the story: 401 before signing in, 422 for the wrong number.
    if (message.type() === "error" && !/status of (401|422)/.test(message.text()))
      errors.push(message.text());
  });

  await page.goto("/");
  await shot(page, "1-sign-in");
  await page.getByRole("button", { name: "Sign in as analyst" }).click();
  await page.getByLabel("What do you want to know?").fill(QUESTION);
  await shot(page, "2-ask");
  await page.getByRole("button", { name: "Ask" }).click();

  await expect(page.getByText("Fetching hospital data")).toBeVisible();
  await shot(page, "3-progress");
  await expect(page.getByText("Ready for review")).toBeVisible();
  await expect(page.getByRole("button", { name: "Approve report" })).toHaveCount(0);

  await switchTo(page, "reviewer");
  await page.getByRole("button", { name: "Average wait change, ORTHO" }).first().click();
  await expect(page.locator("details[open]")).toContainText("change");
  await expect(page.getByText("Check: This is only partly supported")).toBeVisible();
  await shot(page, "4-review");

  await page.getByRole("button", { name: "Send back with notes" }).click();
  await page.getByLabel("What should the next draft do differently?").fill("Mention staffing.");
  await page.getByRole("button", { name: "Send back" }).click();
  await expect(page.getByText("Draft 2")).toBeVisible();
  await expect(page.getByText("Fewer clinicians were on shift")).toBeVisible();

  // An edit with a wrong number is refused, and the refusal says which number.
  await page.getByRole("button", { name: "Edit" }).click();
  const summary = page.getByRole("textbox", { name: "Summary" });
  const text = await summary.inputValue();
  await summary.fill("The wait rose by 999 minutes.");
  await page.getByRole("button", { name: "Approve edited report" }).click();
  await expect(page.getByRole("alert")).toContainText("999");
  await shot(page, "5-blocked");
  await summary.fill(`${text} This needs a closer look.`);
  await page.getByRole("button", { name: "Approve edited report" }).click();
  await expect(page.getByText("Approved by reviewer")).toBeVisible();

  await switchTo(page, "analyst");
  await expect(page.getByText("This needs a closer look.")).toBeVisible();
  await shot(page, "6-approved");
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Download as Markdown" }).click(),
  ]);
  expect(download.suggestedFilename()).toMatch(/^report-.*\.md$/);
  expect(await readFile(await download.path(), "utf8")).toContain("This needs a closer look.");

  await page.setViewportSize({ width: 390, height: 800 });
  const width = await page.evaluate(() => document.documentElement.scrollWidth);
  expect(width).toBeLessThanOrEqual(390);
  await shot(page, "7-phone");
  expect(errors).toEqual([]);
});

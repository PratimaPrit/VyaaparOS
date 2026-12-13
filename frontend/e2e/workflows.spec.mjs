import { test, expect } from "@playwright/test";
import { tmpdir } from "node:os";
import { join } from "node:path";
test("receivables open and download the corresponding invoice PDF", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Receivables", exact: true }).click();
  await page
    .getByRole("button", { name: "View invoice INV-1001" })
    .press("Enter");
  const dialog = page.getByRole("dialog", { name: "Invoice INV-1001" });
  await expect(dialog.getByRole("img", {name:"Invoice INV-1001, page 1"})).toBeVisible();
  const download = page.waitForEvent("download");
  await dialog.getByRole("link", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe("INV-1001.pdf");
  await dialog.getByRole("button", { name: "Close invoice" }).click();
  await page.getByText("Rajesh Patel", { exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page.getByRole("button", { name: "View invoice INV-1002" }).click();
  await expect(
    page.getByRole("dialog", { name: "Invoice INV-1002" }).getByRole("img", {name:"Invoice INV-1002, page 1"}),
  ).toBeVisible();
});
test("overdue badges show the original date and calendar days without fetching the PDF", async ({page}) => {
  await page.route("**/api/dashboard?**", async route => {
    const response = await route.fetch();
    const data = await response.json();
    data.today = "2027-01-01";
    for (const [i, due] of ["2026-12-31", "2026-12-28", "2027-01-01", "2026-12-29"].entries()) {
      if(data.invoices[i]) data.invoices[i].due = due;
    }
    if(data.invoices[3]) data.invoices[3].balance = 0;
    await route.fulfill({response, json:data});
  });
  const pdfRequests = [];
  page.on("request", req => { if (req.url().includes("/pdf")) pdfRequests.push(req.url()); });
  await page.goto("/");
  await page.getByRole("button", {name:"Receivables", exact:true}).click();
  const first = page.getByRole("button", {name:"Overdue details for INV-1001"});
  await first.click();
  const dialog = page.getByRole("dialog", {name:"Overdue details"});
  await expect(dialog.getByText("31 December 2026")).toBeVisible();
  await expect(dialog.getByText("1 day overdue", {exact:true})).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(first).toBeFocused();
  await page.getByRole("button", {name:"Overdue details for INV-1002"}).press("Enter");
  await expect(dialog.getByText("4 days overdue", {exact:true})).toBeVisible();
  await dialog.getByRole("button", {name:"Close overdue details"}).click();
  await expect(page.getByRole("button", {name:/Overdue details for INV-100[34]/})).toHaveCount(0);
  expect(pdfRequests).toHaveLength(0);
});
test("owner reviews and executes the reference workflow, then reopens its receipts", async ({
  page,
}) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Workspace overview" }),
  ).toBeVisible();
  await page.screenshot({ path: join(tmpdir(), "vyapaar-overview.png") });
  await page.getByRole("button", { name: /Order and send reminders/ }).click();
  await page.getByRole("button", { name: "Prepare plan" }).click();
  await expect(page.getByText("₹8,500", { exact: true })).toBeVisible();
  await expect(page.getByText("₹1,500", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Approve plan" }).click();
  await expect(page.locator(".heading-row .badge")).toHaveText("Completed");
  await page.reload();
  await page
    .getByRole("button", { name: /Order 50 rice packets by tomorrow under/ })
    .click();
  await expect(page.locator("code").first()).toHaveText(/^PO-/);
  await expect(page.locator("details")).toHaveCount(12);
  await page.getByRole("button", { name: "Inventory", exact: true }).click();
  await page.getByRole("textbox", { name: "Search Inventory" }).fill("rice");
  await expect(page.locator("tbody tr")).toHaveCount(2);
  await page.getByRole("button", { name: "Receivables", exact: true }).click();
  await expect(page.locator("tbody tr")).toHaveCount(12);
});
test("mobile clarification and staff review", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "New workflow" }).click();
  await page
    .getByLabel("Your request")
    .fill("Order 50 rice under ₹10,000 by tomorrow");
  await page.getByRole("button", { name: "Prepare plan" }).click();
  await page.getByLabel("Item and pack").selectOption("rice-1kg");
  await page.getByRole("button", { name: "Save and review" }).click();
  await expect(
    page.getByRole("button", { name: "Approve plan" }),
  ).toBeEnabled();
  await page.locator(".account").click();
  await page
    .getByRole("combobox", { name: "Role", exact: true })
    .selectOption("staff");
  await page.getByRole("button", { name: "Switch session" }).click();
  await page.getByRole("button", { name: /Order 50 rice under/ }).click();
  await expect(
    page.getByRole("button", { name: "Approve plan" }),
  ).toBeDisabled();
  await expect(page.locator("body")).toHaveJSProperty("scrollWidth", 390);
});

import { test, expect } from "@playwright/test";
import { tmpdir } from "node:os";
import { join } from "node:path";
test("billing invoice numbers open and download the corresponding invoice PDF", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Billing", exact: true }).click();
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
  await page.getByRole("button", {name:"Billing", exact:true}).click();
  const first = page.getByRole("button", {name:"Overdue details for INV-1001"});
  await first.click();
  const dialog = page.getByRole("dialog", {name:"Overdue details"});
  await expect(dialog.getByText("31 December 2026")).toBeVisible();
  await expect(dialog.getByText("1 day overdue", {exact:true})).toBeVisible();
  await expect(dialog.getByText("SMS reminder")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(first).toBeFocused();
  await page.getByRole("button", {name:"Overdue details for INV-1002"}).press("Enter");
  await expect(dialog.getByText("4 days overdue", {exact:true})).toBeVisible();
  await dialog.getByRole("button", {name:"Close overdue details"}).click();
  await expect(page.getByRole("button", {name:/Overdue details for INV-100[34]/})).toHaveCount(0);
  await page.getByRole("button", {name:"Send alert for INV-1002"}).click();
  await expect(dialog.getByText("SMS reminder")).toBeVisible();
  await dialog.getByRole("button", {name:"Close overdue details"}).click();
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
  await page.getByRole("button", { name: /Order stock \+ collect udhaar/ }).click();
  await page.getByRole("button", { name: "Prepare plan" }).click();
  await expect(page.getByText("₹8,500", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Approve plan" }).click();
  await expect(page.locator(".heading-row .badge")).toHaveText("Completed");
  await page.reload();
  await page
    .getByRole("button", { name: /Order 50 rice packets by tomorrow/ })
    .click();
  await expect(page.locator(".panel code").first()).toHaveText(/^PO-/);
  await expect(page.locator("details")).toHaveCount(10);
  await expect(page.getByRole("navigation", {name:"Reminders pages"}).getByText("1–10 of 12")).toBeVisible();
  await page.getByRole("button", { name: "Inventory", exact: true }).click();
  await page.getByRole("textbox", { name: "Search Inventory" }).fill("rice");
  await expect(page.locator("tbody tr")).toHaveCount(2);
  await page.getByRole("button", { name: "Billing", exact: true }).click();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await expect(page.getByRole("navigation", {name:"Bills pages"}).getByText("1–10 of 12")).toBeVisible();
  await expect(page.getByRole("button", { name: "Receivables", exact: true })).toHaveCount(0);
});
test("mobile clarification and staff review", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await page.getByRole("button", { name: "New order", exact: true }).click();
  await page
    .getByLabel("Your request")
    .fill("Order 50 rice by tomorrow");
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
  await page.getByRole("button", { name: /Order 50 rice by tomorrow/ }).click();
  await expect(
    page.getByRole("button", { name: "Approve plan" }),
  ).toBeDisabled();
  await expect(page.locator("body")).toHaveJSProperty("scrollWidth", 390);
});
test("billing a new customer as overdue, then marking it paid, takes the stock", async ({page}) => {
  const mobile = "9" + String(Date.now()).slice(-9);
  const name = "E2E Customer " + mobile.slice(-4);
  await page.goto("/");
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  const available = page.locator("tbody tr").filter({hasText:"Rice"}).filter({hasText:"1 kg packet"})
    .first().locator('td[data-label="Available"]');
  await expect(available).toHaveText(/^\d+$/);
  const before = Number(await available.textContent());
  await page.getByRole("button", {name:"Billing", exact:true}).click();
  await page.getByLabel("Find customer by mobile number").fill(mobile);
  await page.getByRole("button", {name:`Use “${mobile}”`}).click();
  await page.getByLabel("Name", {exact:true}).fill(name);
  await page.getByLabel("Item 1", {exact:true}).selectOption("rice-1kg");
  await page.getByLabel("Item 1 quantity").fill("1");
  await page.getByRole("button", {name:"Not paid (overdue)"}).click();
  await expect(page.getByRole("status").filter({hasText:/^Saved INV-/})).toBeVisible();
  const row = page.locator("tbody tr", {hasText:name});
  await expect(row.getByText("Due today", {exact:true})).toBeVisible();
  await row.getByRole("button", {name:/^Mark .+ paid$/}).click();
  await expect(row.getByText("Paid", {exact:true})).toBeVisible();
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await expect(available).toHaveText(String(before - 1));
});
test("bills are paged ten at a time and searching shows matches from any page", async ({page}) => {
  await page.goto("/");
  await page.getByRole("button", {name:"Billing", exact:true}).click();
  const pager = page.getByRole("navigation", {name:"Bills pages"});
  await expect(pager.getByText(/^1–10 of \d+$/)).toBeVisible();
  await expect(page.locator("tbody tr")).toHaveCount(10);
  await pager.getByRole("button", {name:"Next"}).click();
  await expect(pager.getByText(/^Page 2 of \d+$/)).toBeVisible();
  await expect(page.getByRole("button", {name:"View invoice INV-1012"})).toBeVisible();
  await page.getByRole("textbox", {name:"Search bills"}).fill("Anita");
  await expect(page.getByRole("button", {name:"View invoice INV-1001"})).toBeVisible();
  await expect(pager).toHaveCount(0);
});
test("a 5 kg bag can be sold loose by the kg", async ({page}) => {
  await page.goto("/");
  await page.getByRole("button", {name:"Billing", exact:true}).click();
  await page.getByLabel("Name", {exact:true}).fill("Loose Buyer");
  await page.getByLabel("Item 1", {exact:true}).selectOption("atta-5kg");
  await page.getByLabel("Item 1 sold as").selectOption("loose");
  await expect(page.getByLabel("Item 1 price per kg in rupees")).toHaveValue("49.00");
  await page.getByLabel("Item 1 quantity in kg").fill("1.5");
  await expect(page.locator(".bill-actions strong")).toHaveText("Total ₹73.50");
  await page.getByRole("button", {name:"Paid", exact:true}).click();
  await expect(page.getByRole("status").filter({hasText:/^Saved INV-\d+ for Loose Buyer: ₹73\.50, paid\.$/})).toBeVisible();
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await expect(page.locator("tbody tr").filter({hasText:"Wheat flour"}).locator('td[data-label="Available"]'))
    .toHaveText("41 + 3.5 kg open");
});
/** Demo session switcher: become `role` (owner, staff or admin). */
async function actAs(page, role) {
  await page.locator(".account").click();
  await page.getByRole("combobox", { name: "Role", exact: true }).selectOption(role);
  await page.getByRole("button", { name: "Switch session" }).click();
}
/** Admin: open a merchant from the header switcher. */
async function openMerchant(page, name) {
  await page.getByRole("combobox", { name: "Merchant", exact: true }).selectOption({ label: name });
  await expect(page.locator(".account")).toContainText(name);
}
test("admin toggles inventory supplier availability and sees a notice", async ({page}) => {
  await page.goto("/");
  await actAs(page, "admin");
  await expect(page.getByRole("heading", {name:"Choose a merchant"})).toBeVisible();
  await openMerchant(page, "Sharma Kirana Store");
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await page.getByRole("button", {name:"Supplier quotes for Rice 1 kg packet"}).click();
  await page.getByRole("button", {name:"Mark Supplier B unavailable"}).click();
  await expect(page.getByRole("status").filter({hasText:"Supplier B marked unavailable."})).toBeVisible();
  await page.getByRole("button", {name:"Mark Supplier B available"}).click();
  await expect(page.getByRole("status").filter({hasText:"Supplier B marked available."})).toBeVisible();
});
test("owner sees inventory read-only and the shop name without its merchant ID", async ({page}) => {
  await page.goto("/");
  await expect(page.locator(".side-bottom")).toContainText("Sharma Kirana Store");
  await expect(page.locator(".side-bottom")).toContainText("Shop owner");
  await expect(page.getByText(/merchant_[0-9a-f-]{36}/)).toHaveCount(0);
  await expect(page.getByRole("button", {name:"Admin", exact:true})).toHaveCount(0);
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await expect(page.locator("tbody tr").filter({hasText:"Sugar"})).toBeVisible();
  await expect(page.getByRole("button", {name:/^Edit /})).toHaveCount(0);
  await expect(page.getByRole("button", {name:"Add item"})).toHaveCount(0);
  await page.getByRole("button", {name:"Supplier quotes for Rice 1 kg packet"}).click();
  await expect(page.getByRole("table", {name:"Supplier quotes for rice-1kg"}).getByText("Supplier B")).toBeVisible();
  await expect(page.getByRole("button", {name:/^Mark Supplier /})).toHaveCount(0);
});
test("admin edits a stock count and adds an item, and the inventory shows both", async ({page}) => {
  const sku = "tea-" + String(Date.now()).slice(-6);
  await page.goto("/");
  await actAs(page, "admin");
  await openMerchant(page, "Sharma Kirana Store");
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await page.getByRole("button", {name:"Edit Sugar 1 kg packet"}).click();
  const form = page.getByRole("form", {name:"Edit Sugar 1 kg packet"});
  await form.getByLabel("Sealed packs in stock").fill("77");
  await form.getByRole("button", {name:"Save"}).click();
  await expect(page.getByRole("status").filter({hasText:"Saved Sugar 1 kg packet."})).toBeVisible();
  await expect(page.locator("tbody tr").filter({hasText:"Sugar"}).first().locator('td[data-label="Available"]'))
    .toHaveText("77");
  await page.getByRole("button", {name:"Add item"}).click();
  const add = page.getByRole("form", {name:"Add item"});
  await add.getByLabel("Item ID").fill(sku);
  await add.getByLabel("Name", {exact:true}).fill("E2E Tea");
  await add.getByLabel("Pack", {exact:true}).fill("250 g packet");
  await add.getByLabel("Sealed packs in stock").fill("12");
  await add.getByLabel("Reorder level").fill("4");
  await add.getByLabel("Selling price (₹)").fill("65");
  await add.getByRole("button", {name:"Add item"}).click();
  await expect(page.getByRole("status").filter({hasText:"Added E2E Tea 250 g packet."})).toBeVisible();
  await expect(page.locator("tbody tr").filter({hasText:"E2E Tea"}).locator('td[data-label="Available"]'))
    .toHaveText("12");
});
test("admin invites by email, sees the invite pending, then revokes it", async ({page}) => {
  const email = `invitee-${Date.now()}@example.com`;
  await page.goto("/");
  await actAs(page, "admin");
  await openMerchant(page, "Sharma Kirana Store");
  const form = page.getByRole("form", {name:"Invite by email"});
  await form.getByLabel("Email").fill(email);
  await form.getByLabel("Role").selectOption("staff");
  await form.getByRole("button", {name:"Send invite"}).click();
  await expect(page.getByRole("status").filter({hasText:"Invite saved (email sending needs Firebase sign-in)"})).toBeVisible();
  const row = page.getByRole("table", {name:"Invitations to Sharma Kirana Store"}).locator("tr", {hasText:email});
  await expect(row.getByText("Pending", {exact:true})).toBeVisible();
  await expect(row.getByText("Shop staff", {exact:true})).toBeVisible();
  await row.getByRole("button", {name:"Revoke invite to " + email}).click();
  await expect(row.getByText("Revoked", {exact:true})).toBeVisible();
  await expect(row.getByRole("button", {name:"Revoke invite to " + email})).toHaveCount(0);
});
test("owner invites staff from the Team tab and revokes it; staff see no Team tab", async ({page}) => {
  const email = `staff-${Date.now()}@example.com`;
  await page.goto("/");
  await expect(page.getByRole("button", {name:"Admin", exact:true})).toHaveCount(0);
  await page.getByRole("button", {name:"Team", exact:true}).click();
  await expect(page.getByRole("heading", {name:"Team", exact:true})).toBeVisible();
  await expect(page.getByRole("heading", {name:"Members of Sharma Kirana Store"})).toBeVisible();
  const form = page.getByRole("form", {name:"Invite by email"});
  await expect(form.getByRole("combobox")).toHaveCount(0);
  await expect(form.getByText("Shop staff", {exact:true})).toBeVisible();
  await expect(page.getByRole("form", {name:"Add member"})).toHaveCount(0);
  await form.getByLabel("Email").fill(email);
  await form.getByRole("button", {name:"Send invite"}).click();
  await expect(page.getByRole("status").filter({hasText:"Invite saved (email sending needs Firebase sign-in)"})).toBeVisible();
  const row = page.getByRole("table", {name:"Invitations to Sharma Kirana Store"}).locator("tr", {hasText:email});
  await expect(row.getByText("Pending", {exact:true})).toBeVisible();
  await expect(row.getByText("Shop staff", {exact:true})).toBeVisible();
  await row.getByRole("button", {name:"Revoke invite to " + email}).click();
  await expect(row.getByText("Revoked", {exact:true})).toBeVisible();
  await actAs(page, "staff");
  await expect(page.getByRole("heading", {name:"Workspace overview"})).toBeVisible();
  await expect(page.getByRole("button", {name:"Team", exact:true})).toHaveCount(0);
});
test("owner adds a new item while ordering; staff cannot", async ({page}) => {
  const suffix = String(Date.now()).slice(-6);
  const name = "E2E Millet " + suffix, pack = "10 kg bag", supplier = "Local Mandi " + suffix;
  await page.goto("/");
  await page.getByRole("button", {name:"New order", exact:true}).click();
  await page.getByLabel("Your request").fill("Order 50 rice by tomorrow");
  await page.getByRole("button", {name:"Prepare plan"}).click();
  await page.getByLabel("Item and pack").selectOption({label:"+ Add a new item…"});
  const fields = page.getByRole("group", {name:"New item"});
  await fields.getByLabel("Item name").fill(name);
  await fields.getByLabel("Pack size").fill(pack);
  await fields.getByLabel("Supplier").fill(supplier);
  await fields.getByLabel("Price per pack (₹)").fill("250");
  await page.getByLabel("Quantity in bags").fill("4");
  await page.getByRole("button", {name:"Save and review"}).click();
  const card = page.locator("section.panel", {has: page.getByRole("heading", {name:"Purchase order"})});
  await expect(card).toContainText(supplier);
  await expect(card).toContainText(name + " · " + pack);
  await expect(card).toContainText("₹1,000");
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await expect(page.locator("tbody tr").filter({hasText:name}).locator('td[data-label="Available"]')).toHaveText("0");
  await actAs(page, "staff");
  await page.getByRole("button", {name:"New order", exact:true}).click();
  await page.getByLabel("Your request").fill("Order 50 rice by tomorrow");
  await page.getByRole("button", {name:"Prepare plan"}).click();
  await expect(page.getByLabel("Item and pack")).toBeVisible();
  await expect(page.getByLabel("Item and pack").locator("option", {hasText:"Add a new item"})).toHaveCount(0);
});
test("admin switches merchant by merchant ID", async ({page}) => {
  await page.goto("/");
  await actAs(page, "admin");
  const row = page.locator("tbody tr").filter({hasText:"Mehta Wholesale"});
  await expect(row.locator("code")).toHaveText(/^merchant_[0-9a-f-]{36}$/);
  const id = (await row.locator("code").textContent()).trim();
  const merchantId = page.getByRole("textbox", {name:"Merchant ID"});
  await merchantId.fill("merchant_00000000-0000-4000-8000-000000000000");
  await page.getByRole("button", {name:"Open merchant"}).click();
  await expect(page.getByRole("alert").filter({hasText:"Merchant not found."})).toBeVisible();
  await expect(page.getByRole("button", {name:"Inventory", exact:true})).toHaveCount(0);
  await merchantId.fill(id);
  await page.getByRole("button", {name:"Open merchant"}).click();
  await expect(page.locator(".account")).toContainText("Mehta Wholesale");
  await expect(page.locator(".side-bottom")).toContainText("Mehta Wholesale");
  await expect(page.getByRole("heading", {name:"Members of Mehta Wholesale"})).toBeVisible();
  await page.getByRole("button", {name:"Inventory", exact:true}).click();
  await expect(page.locator("tbody tr").filter({hasText:"Sugar"})).toBeVisible();
  await expect(page.getByRole("button", {name:"Edit Sugar 1 kg packet"})).toBeVisible();
});

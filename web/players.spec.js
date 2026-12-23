import { test, expect } from "@playwright/test";
for (const width of [390, 1280])
  test(`linked edition at ${width}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.goto("/");
    const dot = page.locator('circle[aria-label="Miles Wells"]');
    await dot.click();
    await expect(page.locator("aside")).toContainText("Miles Wells");
    await expect(page.locator(".selected")).toContainText("Miles Wells");
    await expect(page.locator(".selected svg")).toHaveCSS(
      "color",
      "rgb(245, 132, 38)",
    );
    await page.locator("tbody").getByText("Kai Reid").click();
    await expect(page.locator("circle[aria-pressed=true]")).toHaveAttribute(
      "aria-label",
      "Kai Reid",
    );
    await expect(page.locator("aside")).toContainText("Kai Reid");
    await page.getByText("Defense", { exact: true }).click();
    await expect(page.locator("tbody tr").first()).toContainText("Jesse Gray");
    await page.getByRole("searchbox").fill("nyk");
    await expect(page.locator("tbody tr")).toHaveCount(2);
    await expect(page.locator("circle")).toHaveCount(2);
    for (const selector of ["header", "nav", ".plot", ".scroll"]) {
      const box = await page.locator(selector).boundingBox();
      expect(box.width).toBeGreaterThan(280);
      expect(box.x + box.width).toBeLessThanOrEqual(width);
    }
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(width);
    await page.getByText("View profile").click();
    await expect(page.locator("aside")).toContainText("Player profile");
    await page.getByText("Track Record").click();
    await expect(page.getByText(/Illustrative only/)).toBeVisible();
    await expect(page.locator("tbody tr")).toHaveCount(2);
  });

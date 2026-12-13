import { expect, test } from "@playwright/test";

import {
  common,
  landing,
  NEVER_INTERSECTING,
  scene,
} from "./landing-shared.ts";

// Story 9.1: landing ở chế độ stage (WebGL phần mềm SwiftShader). Playwright chỉ cho đặt
// `launchOptions` ở cấp file (đổi launchOptions buộc tạo worker mới), nên các test này tách khỏi
// landing.spec.ts.

test.use({
  launchOptions: {
    args: ["--enable-unsafe-swiftshader", "--use-gl=swiftshader"],
  },
});

test("chỉ cảnh đang hiện hết inert; bấm bước Nhật ký tới cảnh 7 và focus tiêu đề", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.locator("[data-stage-mode]")).toHaveAttribute(
    "data-stage-mode",
    "stage",
  );

  await expect(scene(page, 0)).not.toHaveAttribute("inert");
  for (let index = 1; index < 8; index++)
    await expect(scene(page, index)).toHaveAttribute("inert", "");
  await expect(page.locator("[data-stage] img")).toBeAttached();
  await expect(page.locator("[data-stage]")).toHaveAttribute(
    "aria-hidden",
    "true",
  );

  const steps = page.getByRole("navigation", { name: landing.steps.label });
  await steps
    .getByRole("button", { name: landing.scene7.step, exact: true })
    .click();
  await expect(scene(page, 7)).not.toHaveAttribute("inert");
  await expect(scene(page, 6)).toHaveAttribute("inert", "");
  await expect(
    page.getByRole("heading", { name: landing.scene7.title }),
  ).toBeFocused();

  // Cuộn tới cảnh 4: cảnh 3 và 5 inert.
  await page
    .locator("#ha-bai")
    .evaluate((element) => element.scrollIntoView({ block: "start" }));
  await expect(scene(page, 4)).not.toHaveAttribute("inert");
  await expect(scene(page, 3)).toHaveAttribute("inert", "");
  await expect(scene(page, 5)).toHaveAttribute("inert", "");
});

test("khoảng cách giữa cảnh 0 và cảnh 1 không làm mọi cảnh inert, danh sách bước vẫn hiện", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.locator("[data-stage-mode]")).toHaveAttribute(
    "data-stage-mode",
    "stage",
  );
  const steps = page.getByRole("navigation", { name: landing.steps.label });
  // Cuộn từng đoạn qua hết các cảnh: lúc nào cũng có đúng một cảnh hết inert.
  const sceneBottom = await page
    .locator("#nhat-ky")
    .evaluate((element) => element.getBoundingClientRect().bottom);
  for (let y = 0; y < sceneBottom - 900; y += 300) {
    await page.evaluate(`window.scrollTo(0, ${y})`);
    await expect(
      page.locator("section[data-scene]:not([inert])"),
      `scrollY ${y}`,
    ).toHaveCount(1);
    await expect(steps).toBeVisible();
  }
});

test('bàn phím: Tab đầu tiên là "Bỏ qua tới nội dung", không vào nút của cảnh đang inert', async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/");
  await expect(page.locator("[data-stage-mode]")).toHaveAttribute(
    "data-stage-mode",
    "stage",
  );
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: common.skipToContent });
  await expect(skip).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.locator("main#noi-dung")).toBeFocused();

  for (let press = 0; press < 12; press++) {
    await page.keyboard.press("Tab");
    const insideInert = await page.evaluate<boolean>(
      "Boolean(document.activeElement?.closest('[inert]'))",
    );
    expect(insideInert, "focus không rơi vào cảnh inert").toBe(false);
    const onBody = await page.evaluate<boolean>(
      "document.activeElement === document.body",
    );
    expect(onBody, "focus không rơi về body").toBe(false);
  }
});

test("mở thẳng /#nhat-ky: tới cảnh 7, cảnh 7 hết inert, focus tiêu đề", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#nhat-ky");
  await expect(scene(page, 7)).not.toHaveAttribute("inert");
  await expect(
    page.getByRole("heading", { name: landing.scene7.title }),
  ).toBeFocused();
});

test("điện thoại: sân khấu không có ảnh, ảnh cảng không bị tải trước", async ({
  page,
}) => {
  // Chỉ đếm lần tải ảnh thật: ở Vite dev, `import ảnh from '….jpg'` sinh request module
  // `cta-port.jpg?import` (chỉ trả đường dẫn), không phải tải ảnh.
  const requests: string[] = [];
  page.on("request", (request) => {
    if (request.resourceType() === "image") requests.push(request.url());
  });
  await page.addInitScript(NEVER_INTERSECTING);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  await expect(page.locator("[data-stage-mode]")).toHaveAttribute(
    "data-stage-mode",
    "stage",
  );
  await expect(page.locator("[data-stage] img")).toHaveCount(0);
  await page.waitForTimeout(1000);
  expect(
    requests.filter((url) => /cta-port/.test(url)),
    "chưa tải ảnh cảng",
  ).toEqual([]);
});

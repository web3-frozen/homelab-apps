import { createRequire } from "node:module";
import { MarketError } from "./data.ts";
import process from "node:process";

const { firefox } = createRequire(import.meta.url)("playwright-core");

export async function inspectPage(page, source) {
  return await page.evaluate((id) => {
    const text = (e) => e?.innerText?.trim() ?? "";
    if (
      /已下架|已售完|已售罄|商品已結束|商品不存在|此商品已出售|請完成驗證|安全驗證|Access denied|Just a moment/i
        .test(text(document.body))
    ) return [];
    if (id) {
      const blocks = document.querySelectorAll(".main-info");
      if (blocks.length !== 1 || !blocks[0].getBoundingClientRect().height) {
        return [];
      }
      const root = blocks[0];
      const heading = root.querySelector("h1");
      const category = text(heading?.querySelector(".type-tag"));
      const label = text(heading);
      const prices = root.querySelectorAll(".price-wrap");
      const price = prices[0];
      if (
        prices.length !== 1 || price.children.length !== 2 ||
        text(price).match(/已售/g)?.length !== 1
      ) return [];
      const counters = text(price.lastElementChild).replace(/\s/g, "")
        .match(/^(?:瀏覽[0-9,.]+[萬億]?\/)?已售([0-9,]+)$/u);
      return [{
        id,
        section: text(root.querySelector("p")).slice(0, 80),
        category: category.slice(0, 20),
        title:
          (label.startsWith(category) ? label.slice(category.length) : label)
            .slice(0, 140),
        price: text(price?.firstElementChild).slice(0, 24),
        sold: counters?.[1],
      }];
    }
    const header = text(document.querySelector(".table-header,.table-head"))
      .replace(/\s/g, "");
    if (
      header !== "商品標題單件價格庫存瀏覽量" ||
      document.querySelector("label.com-checkbox input:checked")
    ) return [];
    const items = [...document.querySelectorAll(".table-body > .list-item")];
    return items.filter((e) =>
      e.getBoundingClientRect().height > 0 &&
      e.querySelector("a.list-item-title-txt")
    )
      .slice(0, 61).map((e) => {
        const a = e.querySelector("a.list-item-title-txt");
        const bread = text(e.querySelector(".list-item-bread > div")).split(
          "/",
        );
        const category = bread.pop() ?? "";
        return {
          id: a.origin === "https://www.8591.com.tw"
            ? a.pathname.match(/^\/v3\/mall\/detail\/(\d+)$/)?.[1] ?? ""
            : "",
          section: bread.join("/").slice(0, 80),
          category: category.slice(0, 20),
          title: text(a).slice(0, 140),
          price: text(e.querySelector(".list-item-price")).slice(0, 24),
        };
      });
  }, source.id ?? null);
}

export async function launch() {
  return await firefox.launch({
    headless: true,
    timeout: 15000,
    env: {
      HOME: process.env.HOME,
      PATH: "/usr/local/bin:/usr/bin:/bin",
      LANG: "C.UTF-8",
    },
    firefoxUserPrefs: {
      "network.http.redirection-limit": 0,
      "network.dns.disablePrefetch": true,
      "network.prefetch-next": false,
      "network.predictor.enabled": false,
    },
  });
}

export async function isolatedPage(browser) {
  return await browser.newPage({
    javaScriptEnabled: false,
    acceptDownloads: false,
    serviceWorkers: "block",
  });
}

export async function openPage(page, url) {
  let used = false;
  await page.context().route("**/*", async (route) => {
    const req = route.request();
    if (
      used || req.method() !== "GET" || req.url() !== url ||
      !req.isNavigationRequest() || req.frame() !== page.mainFrame() ||
      req.redirectedFrom()
    ) {
      return await route.abort();
    }
    used = true;
    await route.continue();
  });
  const response = await page.goto(url, {
    waitUntil: "domcontentloaded",
    timeout: 18000,
  });
  if (
    !response || !used || response.status() !== 200 ||
    page.url() !== url ||
    !/^text\/html\b/i.test(response.headers()["content-type"] ?? "")
  ) {
    throw new MarketError(
      "8591 未提供商品頁，HTTP " + (response?.status() ?? "未知"),
    );
  }
}

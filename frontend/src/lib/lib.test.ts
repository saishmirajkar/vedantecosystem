import { describe, expect, it } from "vitest";
import { lineTotal } from "./pricing";
import { cell, humanize, localDateTime, moneyCompact, pctNumber, setLocale } from "./format";
import { rowsOf } from "./data";

describe("pricing mirrors the server", () => {
  it("rounds the line before tax", () => {
    expect(lineTotal(30, 2, 0)).toBe(60);
    expect(lineTotal(99.99, 3, 18)).toBe(353.96); // 299.97 + 53.99
    expect(lineTotal(0.1, 3, 5)).toBe(0.32); // 0.30 + 0.02 (half-up)
  });
});

describe("format", () => {
  setLocale({ currency: "INR", locale: "en-IN", timezone: "Asia/Kolkata" });
  it("humanizes keys", () => expect(humanize("pending_approval")).toBe("Pending approval"));
  it("formats money-like keys", () => expect(cell("total", "1200.50")).toContain("1,200.50"));
  it("shows a dash for empty values", () => expect(cell("anything", null)).toBe("—"));
  it("builds offset datetimes in the company zone", () => expect(localDateTime("2026-12-08", "10:00")).toBe("2026-12-08T10:00:00+05:30"));
});

describe("rowsOf", () => {
  it("accepts arrays and pages", () => {
    expect(rowsOf([{ a: 1 }])).toEqual([{ a: 1 }]);
    expect(rowsOf({ items: [{ a: 2 }], total: 1, page: 1, page_size: 25 })).toEqual([{ a: 2 }]);
    expect(rowsOf(undefined)).toBeUndefined();
  });
});

describe("RichText inline split", () => {
  it("keeps raw markup out of the output", async () => {
    const { renderToStaticMarkup } = await import("react-dom/server");
    const { createElement } = await import("react");
    const { RichText } = await import("../components/RichText");
    const html = renderToStaticMarkup(createElement(RichText, { text: "**Dues**\n- one _two_\n- <b>three</b>" }));
    expect(html).toContain("<strong>Dues</strong>");
    expect(html).toContain("<em>two</em>");
    expect(html).toContain("&lt;b&gt;three&lt;/b&gt;");
  });
});

describe("dateTime", () => {
  it("shows the year for other years", async () => {
    const { dateTime } = await import("./format");
    expect(dateTime("2036-12-08T13:49:00Z")).toContain("2036");
  });
});

describe("cell formatting of AI metrics", () => {
  it("keeps counts and rates out of currency", () => {
    expect(cell("units_overdue", 99)).toBe("99");
    expect(cell("collection_rate", 0.1)).toBe("0.1%");
    expect(cell("overdue", "568239.50")).toContain("5,68,239.50");
  });
});

describe("board figures", () => {
  it("shortens large amounts in lakh and keeps small ones exact", () => {
    expect(moneyCompact(1602440.29)).toBe("₹16.02L");
    expect(moneyCompact(999.5)).toBe("₹999.50");
    expect(moneyCompact(null)).toBe("—");
  });
  it("formats percentages without a sign and marks unknowns", () => {
    expect(pctNumber(84.166)).toBe("84.2");
    expect(pctNumber(null)).toBe("—");
  });
});

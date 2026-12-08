import { describe, expect, it } from "vitest";
import { lineTotal } from "./pricing";
import { cell, humanize, localDateTime, setLocale } from "./format";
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

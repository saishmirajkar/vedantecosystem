import { describe, expect, it } from "vitest";
import { dayCount, entriesLabel, gatePassLine, hhmm, passWindowLabel, severalDayBody, severalDayProblem } from "./passWindow";

const several = { valid_from: "2026-12-20T10:00:00+05:30", valid_until: "2026-12-23T22:00:00+05:30",
  daily_start: "10:00:00", daily_end: "22:00:00", single_use: false, use_count: 2 };

describe("several-day passes", () => {
  it("counts days inclusively", () => {
    expect(dayCount("2026-12-20", "2026-12-23")).toBe(4);
    expect(dayCount("2026-12-20", "2026-12-20")).toBe(1);
    expect(dayCount("2026-12-31", "2027-01-02")).toBe(3);
    expect(dayCount("2026-12-23", "2026-12-20")).toBe(-2);
  });

  it("checks the form before sending", () => {
    const ok = { first: "2026-12-20", last: "2026-12-23", from: "10:00", until: "22:00" };
    expect(severalDayProblem(ok)).toBeNull();
    expect(severalDayProblem({ ...ok, last: "2026-12-19" })).toMatch(/last day/);
    expect(severalDayProblem({ ...ok, last: "2027-01-25" })).toMatch(/at most 30 days/);
    expect(severalDayProblem({ ...ok, until: "09:00" })).toMatch(/end time/);
  });

  it("builds the request body", () => {
    expect(severalDayBody({ first: "2026-12-20", last: "2026-12-23", from: "10:00", until: "22:00" })).toEqual({
      valid_from: "2026-12-20T10:00:00+05:30", valid_until: "2026-12-23T22:00:00+05:30",
      daily_start: "10:00", daily_end: "22:00", single_use: false });
  });

  it("labels the window, the entries and the gate line", () => {
    expect(hhmm("10:00:00")).toBe("10:00");
    expect(passWindowLabel(several)).toBe("20 Dec – 23 Dec · 10:00–22:00 each day");
    expect(passWindowLabel({ ...several, valid_until: "2026-12-20T22:00:00+05:30" })).toBe("20 Dec · 10:00–22:00 each day");
    expect(entriesLabel(several)).toBe("Entered 2 times");
    expect(entriesLabel({ single_use: true, use_count: 0 })).toBe("One entry");
    expect(gatePassLine(several, 2, 4)).toBe("Several-day pass · day 2 of 4 · 10:00–22:00 daily · entered 2 times before");
    expect(gatePassLine({ ...several, use_count: 0 }, 1, 4)).toContain("first visit");
    expect(gatePassLine({ single_use: true })).toBeNull();
  });
});

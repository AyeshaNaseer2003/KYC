import { describe, expect, it } from "vitest";

import { buildQuery } from "../api/client";
import { formatCount, formatMs, formatPercent, humanizeCode, initials, MATCH_STRENGTH, niceMax, STATUS_TONE } from "./format";

describe("format helpers", () => {
  it("formats percentages and missing values", () => {
    expect(formatPercent(0.873)).toBe("87%");
    expect(formatPercent(0.873, 1)).toBe("87.3%");
    expect(formatPercent(null)).toBe("—");
  });

  it("formats durations", () => {
    expect(formatMs(420.4)).toBe("420 ms");
    expect(formatMs(5618)).toBe("5.6 s");
    expect(formatMs(undefined)).toBe("—");
  });

  it("compacts large counts", () => {
    expect(formatCount(1284)).toBe("1,284");
    expect(formatCount(12_900)).toBe("12.9K");
    expect(formatCount(4_200_000)).toBe("4.2M");
  });

  it("humanizes fraud flag codes", () => {
    expect(humanizeCode("DUPLICATE_ID_DIFFERENT_FACE")).toBe("Duplicate id different face");
  });

  it("builds avatar initials", () => {
    expect(initials("Alex Sample")).toBe("AS");
    expect(initials("ALEXSAMPLE")).toBe("AL");
    expect(initials("  ")).toBe("?");
    expect(initials(null)).toBe("?");
  });

  it("rounds axis maxima to clean numbers", () => {
    expect(niceMax(0)).toBe(1);
    expect(niceMax(7)).toBe(10);
    expect(niceMax(13)).toBe(20);
    expect(niceMax(42)).toBe(50);
  });

  it("maps every status to a tone", () => {
    expect(STATUS_TONE.verified).toBe("good");
    expect(STATUS_TONE.rejected).toBe("critical");
    expect(STATUS_TONE.manual_review).toBe("warning");
  });

  it("orders face-match strengths and never shows a no-match as good", () => {
    const levels = (["not_compared", "no_match", "weak", "good", "strong"] as const).map((s) => MATCH_STRENGTH[s].level);
    expect(levels).toEqual([0, 1, 2, 3, 4]);
    expect(MATCH_STRENGTH.no_match.tone).toBe("critical");
    expect(MATCH_STRENGTH.weak.tone).toBe("warning");
  });
});

describe("buildQuery", () => {
  it("skips empty values", () => {
    expect(buildQuery({ status: "", q: "ali", page: 2, x: undefined })).toBe("?q=ali&page=2");
    expect(buildQuery({})).toBe("");
  });
});

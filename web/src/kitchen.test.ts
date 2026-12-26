import { expect, it } from "vitest";
import { blaze, dice, fall } from "./kitchen";

it("lets a piece fall into its place, faster and faster, and lie still there", () => {
  expect(fall(0.9, 1, 2, 500)).toBeNull();
  const at = [1, 1.2, 1.4].map((t) => fall(t, 1, 2, 500)!.y);
  expect(at[0]).toBe(-500);
  expect(at[2] - at[1]).toBeGreaterThan(at[1] - at[0]);
  const landed = fall(9, 1, 2, 500)!;
  expect(landed.y).toBeCloseTo(0);
  expect(landed.turn).toBeCloseTo(0);
});

it("lights the fire once the last piece is in, and lets it die", () => {
  expect(blaze(-1)).toBe(0);
  expect(blaze(0.5)).toBe(1);
  expect(blaze(3)).toBe(0);
});

it("builds a dish the same way every time", () => {
  const a = dice(11), b = dice(11);
  const first = [a(), a(), a()];
  expect([b(), b(), b()]).toEqual(first);
  expect(first.every((n) => n >= 0 && n < 1)).toBe(true);
});

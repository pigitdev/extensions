import { expect, test } from "bun:test";

test("adds", () => {
  expect(1).toBe(1);
});
test("totals", () => {
  expect(1).toBe(2);
});
test.skip("later", () => {});

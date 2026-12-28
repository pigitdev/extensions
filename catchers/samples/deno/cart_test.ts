Deno.test("adds", () => {});
Deno.test("totals", () => {
  throw new Error("got 1, want 2");
});
Deno.test({ name: "later", ignore: true, fn() {} });

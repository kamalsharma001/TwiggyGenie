import { expect, test } from "vitest";
import { checkApi } from "./health";

const reply = (status: number) => (async () => new Response("{}", { status })) as typeof fetch;

test("maps API responses to states", async () => {
  expect(await checkApi("", reply(200))).toBe("ready");
  expect(await checkApi("", reply(503))).toBe("degraded");
  expect(await checkApi("", reply(404))).toBe("offline");
  expect(await checkApi("", (() => Promise.reject(new Error())) as typeof fetch)).toBe("offline");
});

import { describe, it, expect } from "vitest";
import { newKey, newId, signCookie, readCookie } from "../src/crypto";

describe("crypto", () => {
  it("newkey_format_and_unique", () => {
    const seen = new Set<string>();
    for (let i = 0; i < 1000; i++) {
      const k = newKey();
      expect(k).toMatch(/^[A-Za-z0-9_-]{43}$/);
      seen.add(k);
    }
    expect(seen.size).toBe(1000);
  });
  it("newid_is_uuid", () => {
    expect(newId()).toMatch(/^[0-9a-f-]{36}$/);
  });
  it("cookie_roundtrip", async () => {
    expect(await readCookie(await signCookie("d1", "s"), "s")).toBe("d1");
  });
  it("cookie_tampered_signature_null", async () => {
    const c = await signCookie("d1", "s");
    const last = c.slice(-1) === "A" ? "B" : "A";
    expect(await readCookie(c.slice(0, -1) + last, "s")).toBeNull();
  });
  it("cookie_wrong_secret_null", async () => {
    expect(await readCookie(await signCookie("d1", "s"), "other")).toBeNull();
  });
  it("cookie_null_and_malformed_null", async () => {
    expect(await readCookie(null, "s")).toBeNull();
    expect(await readCookie("nodot", "s")).toBeNull();
    expect(await readCookie(".abc", "s")).toBeNull();
  });
});

describe("schema", () => {
  it("schema_applied_to_test_db", async () => {
    const { env } = await import("cloudflare:workers");
    const rows = await (env as any).DB.prepare(
      "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").all();
    expect(rows.results.map((r: any) => r.name)).toEqual(
      expect.arrayContaining(["subscribers", "devices", "tokens", "rejections", "sends"]));
    const idx = await (env as any).DB.prepare(
      "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_%' ORDER BY name").all();
    expect(idx.results.map((r: any) => r.name)).toEqual(
      ["idx_devices_subscriber", "idx_rejections_day", "idx_tokens_subscriber_purpose"]);
  });
});

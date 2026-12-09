import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { makeRefillView } from "./host.mjs";

const raw = await readFile(process.argv[2] ?? new URL("./.build/refill.wasm", import.meta.url));
const mod = await WebAssembly.compile(raw);
assert.deepEqual(WebAssembly.Module.imports(mod), []);
const refill = await makeRefillView(raw);
assert.deepEqual(refill(4, 12, 6), { suggestedUnits: 6, applyRequired: true });
assert.equal(refill(12, 4, 6).suggestedUnits, 0);
assert.equal(refill(0, 0x7fffffff, 0x7fffffff).suggestedUnits, 0x7fffffff);
assert.throws(() => refill(2, 1, 0x80000000), RangeError);
assert.throws(() => refill(2, -1, 2), RangeError);
console.log("WASM refill view passed");

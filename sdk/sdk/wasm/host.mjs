// The same adapter is usable in a modern browser or in Node.
export async function makeRefillView(trustedWasmBytes) {
    const { instance } = await WebAssembly.instantiate(trustedWasmBytes, {});
    if (typeof instance.exports.refill !== "function") {
        throw new TypeError("expected the KwikMart refill export");
    }
    return function refillView(shelf, target, backroom) {
        for (const n of [shelf, target, backroom]) {
            if (!Number.isInteger(n) || n < 0 || n > 0x7fffffff) {
                throw new RangeError("count must be a nonnegative signed i32");
            }
        }
        const suggestedUnits = instance.exports.refill(shelf, target, backroom);
        if (suggestedUnits < 0 || suggestedUnits > backroom) {
            throw new RangeError("invalid refill suggestion");
        }
        return Object.freeze({ suggestedUnits, applyRequired: true });
    };
}

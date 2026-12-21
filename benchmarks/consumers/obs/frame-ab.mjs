// Alternate identical serialized requests. Verify decoded results outside the timer.
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
const { encode, decode } = createRequire(import.meta.url)("@msgpack/msgpack");
const args = process.argv.slice(2);
const suite = ["--dynamic", "--transform", "--targets"].includes(args.at(-1))
  ? args.pop().slice(2)
  : "standard";
// Four control/candidate pairs, ordered by the selected function address modulo 64.
const placements = args[0] === "--placements";
if (placements) args.shift();
const [before, after, bridge, ...extra] = args;
if (placements) {
  assert(args.length === 8 && new Set(args).size === 8, "Pass four distinct pairs of executables");
} else {
  assert(before && after && !extra.length, "Pass reference, candidate and optional bridge executables");
}
const iterations = Number(process.env.ITERATIONS ?? 10000);
const rounds = Number(process.env.ROUNDS ?? (placements ? 8 : 3));
assert(Number.isSafeInteger(iterations) && iterations > 0);
assert(Number.isSafeInteger(rounds) && rounds > 0);
// Equivalent client messages can arrive in an order that misses the reader's
// sequential field path. Keep array order and change only object key order.
const reversed = process.env.REVERSE_FIELDS === "1";
function reverseFields(value) {
  if (Array.isArray(value)) return value.map(reverseFields);
  if (value === null || typeof value !== "object") return value;
  return Object.fromEntries(
    Object.entries(value).reverse().map(([key, item]) => [key, reverseFields(item)]),
  );
}
// Keep the original seven cases comparable. This separate suite exercises
// WireRaw and checks the mock's settings after the preceding write.
const input = { inputName: "Mic/Aux" };
const settings = {
  device: "monitor",
  enabled: true,
  gain: 0.125,
  routing: { channels: [{ channel: 1 }, { channel: 2 }] },
};
// The mock persists across formats. Distinct X values catch a skipped write.
const transform = (format) => ({
  positionX: format === "json" ? 120.5 : 121.5,
  positionY: 340.25,
  rotation: 45,
  scaleX: 1.25,
  scaleY: 1.25,
  boundsType: "OBS_BOUNDS_SCALE_INNER",
  boundsWidth: 1280,
  boundsHeight: 720,
  cropLeft: 10,
  cropRight: 10,
  cropTop: 5,
  cropBottom: 5,
  cropToBounds: true,
});
const sceneItem = { sceneName: "Scene 1", sceneItemId: 1 };
const suites = {
  transform: [
    ["SetSceneItemTransform", sceneItem, 100],
    ["GetSceneItemTransform", sceneItem, 100],
  ],
  dynamic: [
    ["SetInputSettings", { ...input, inputSettings: settings, overlay: false }, 100],
    ["GetInputSettings", input, 100],
    ["BroadcastCustomEvent", { eventData: { settings, samples: [null, 0, false] } }, 100],
    // Unknown realm exits before filesystem access.
    ["SetPersistentData", { realm: "absent", slotName: "probe", slotValue: settings }, 600],
  ],
  targets: [
    ["GetStats", {}, 100],
    ["GetSourceFilter", { sourceName: "Mic/Aux", filterName: "Gain" }, 100],
    ["GetSceneItemList", { sceneName: "Scene 1" }, 100],
    ["GetSceneList", {}, 100],
    ["GetVideoSettings", {}, 100],
    ["GetMediaInputStatus", { inputName: "Media Source" }, 100],
    ["GetOutputStatus", { outputName: "adv_file_output" }, 100],
    ["GetCurrentSceneTransition", {}, 100],
    ["GetInputVolume", input, 100],
    ["GetRecordStatus", {}, 100],
  ],
  standard: [
    ["GetInputMute", { inputName: "Mic/Aux" }, 100],
    ["GetInputMute", { inputName: "Missing" }, 600],
    ["GetInputVolume", { inputUuid: "uuid-mic" }, 100],
    ["GetSceneItemBlendMethod", { sceneName: "Scene 1", sceneItemId: 1 }, 100],
    ["GetRecordStatus", {}, 100],
    ["GetSceneList", {}, 100],
    ["GetSceneItemList", { sceneName: "Scene 1" }, 100],
  ],
};
const cases = suites[suite];
const samples = [];
for (const format of ["json", "msgpack"]) {
  for (const [requestType, payload, status] of cases) {
    const requestData = requestType === "SetSceneItemTransform"
      ? { ...payload, sceneItemTransform: transform(format) }
      : payload;
    const message = {
      op: 6,
      d: { requestType, requestId: "req", requestData },
    };
    const serialize = (wire) => Buffer.from(format === "json" ? JSON.stringify(wire) : encode(wire));
    samples.push({
      format,
      requestType,
      status,
      bytes: serialize(message),
      reversedBytes: reversed ? serialize(reverseFields(message)) : undefined,
      base: [],
      candidate: [],
      bridge: [],
    });
  }
}
function run(binary, key) {
  const reference = key === null;
  const count = reference ? 1 : iterations;
  const res = spawnSync(binary, [String(count)], {
    encoding: "utf8",
    input: samples
      .map((s) => {
        const bytes = reference ? s.bytes : s.reversedBytes ?? s.bytes;
        return s.format + " " + bytes.toString("hex") + "\n";
      })
      .join(""),
    timeout: 90000,
  });
  assert.equal(res.status, 0, res.error?.message ?? res.stderr);
  const lines = res.stdout.trim().split("\n");
  assert.equal(lines.length, samples.length);
  for (const [i, sample] of samples.entries()) {
    const [elapsed, sum, hex] = lines[i].split(" ");
    const bytes = Buffer.from(hex, "hex");
    assert.equal(Number(sum), count * bytes.length, sample.requestType);
    const value =
      sample.format === "json"
        ? JSON.parse(bytes.toString("utf8"))
        : decode(bytes);
    assert.equal(value.op, 7);
    assert.equal(value.d.requestId, "req");
    assert.equal(value.d.requestType, sample.requestType);
    assert.equal(value.d.requestStatus.code, sample.status);
    if (sample.requestType === "GetInputSettings")
      assert.deepEqual(value.d.responseData.inputSettings, settings);
    if (sample.requestType === "GetSceneItemTransform") {
      const actual = value.d.responseData.sceneItemTransform;
      for (const [field, expected] of Object.entries(transform(sample.format)))
        assert.equal(actual[field], expected, sample.format + " transform." + field);
    }
    sample.value ??= value;
    assert.deepEqual(
      value,
      sample.value,
      sample.format + " " + sample.requestType,
    );
    if (reference) continue;
    const ns = Number(elapsed);
    assert(Number.isFinite(ns) && ns > 0, "Invalid timing from " + binary);
    if (placements) sample.timings[key].push(ns);
    else sample[key].push(ns);
  }
}
const order = placements
  ? args.map((binary, i) => [binary, i])
  : [[before, "base"], [after, "candidate"]];
if (placements) {
  assert(rounds % 8 === 0, "Use a multiple of eight rounds to balance placements");
  for (const sample of samples) sample.timings = args.map(() => []);
} else if (bridge) order.push([bridge, "bridge"]);
// Anchor reversed cases to the ordinary request's response on the control.
if (reversed) run(before, null);
for (let n = 0; n < rounds; n++) {
  for (const [binary, key] of [...order, ...[...order].reverse()]) run(binary, key);
  // Keep the original two-way ABBA order. In three-way runs rotate the
  // middle pair so each variant occupies it once per three rounds.
  if (placements) order.push(...order.splice(0, 3));
  else if (bridge) order.push(order.shift());
}
function median(values) {
  const ordered = [...values].sort((a, b) => a - b);
  return (ordered[ordered.length / 2 - 1] + ordered[ordered.length / 2]) / 2;
}
function placementResults() {
  return {
    suite, iterations, rounds, order: args,
    samples: samples.map(({ format, requestType, status, timings }) => {
      const ratios = [0, 2, 4, 6].map((i) => median(timings[i + 1]) / median(timings[i]));
      return {
        format, requestType, status, timings,
        latency_ratios: ratios,
        latency_ratio: Math.exp(ratios.reduce((sum, n) => sum + Math.log(n), 0) / ratios.length),
      };
    }),
  };
}
function comparisonResults() {
  return {
    before, after, suite, bridge, iterations, rounds,
    samples: samples.map(
      ({ format, requestType, status, base, candidate, bridge: viaJson }) => ({
        format,
        requestType,
        status,
        base,
        candidate,
        base_ns: median(base),
        candidate_ns: median(candidate),
        speedup: median(base) / median(candidate),
        ...(bridge && {
          bridge: viaJson,
          bridge_ns: median(viaJson),
          speedup_vs_bridge: median(viaJson) / median(candidate),
        }),
      }),
    ),
  };
}
const results = placements ? placementResults() : comparisonResults();
if (reversed) results.reversed_fields = true;
console.log(JSON.stringify(results, null, 2));

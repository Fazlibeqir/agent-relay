// Run from a separate npm/pnpm project with pxpipe-proxy@0.18.4 installed.
import {renderTextToImages, transformAnthropicMessages} from "pxpipe-proxy/transform";
import {mkdir, writeFile} from "node:fs/promises";
import {join} from "node:path";

const out = process.argv[2];
if (!out) throw new Error("Usage: node evaluate_pxpipe.mjs <output-directory>");
await mkdir(out, {recursive: true});
const logs = Array.from({length: 120}, (_, i) => JSON.stringify({
  task: `T${i}`, req_id: `req_${(791932 + i * 127).toString(16).padStart(18, "0")}`,
  duration_ms: 12000 + i * 37, status: i % 13 === 0 ? "FAILED" : "PASSED",
  detail: i % 13 === 0
    ? "AssertionError: expected receiver=82 contact=header score=1; actual no contact"
    : "checks completed",
})).join("\n");
const languages = "Albanian: Përshëndetje, çfarë ndryshoi?\nMacedonian: Играчот ја удри топката со глава.\n";
const results = [];
for (const [name, text] of [["logs", logs], ["languages", languages]]) {
  const images = await renderTextToImages(text, {model: "claude-sonnet-5-5", reflow: true});
  for (const [index, page] of images.pages.entries()) {
    await writeFile(join(out, `${name}-${index}.png`), page.png);
  }
  await writeFile(join(out, `${name}.txt`), text);
  results.push({name, chars: text.length, pages: images.pages.map(page => ({
    width: page.width, height: page.height, bytes: page.png.byteLength,
  })), droppedChars: images.droppedChars});
}
for (const model of ["claude-sonnet-5-5", "claude-fable-5", "claude-opus-4-5"]) {
  const body = Buffer.from(JSON.stringify({model, max_tokens: 200,
    system: `Project facts and logs:\n${logs}`,
    messages: [{role: "user", content: "Which task failed, and what is its exact req_id? Preserve the assertion."}],
  }));
  const result = await transformAnthropicMessages({body, model, options: {emitRecoverable: true}});
  results.push({model, applied: result.applied, reason: result.reason,
    raw_request_bytes: body.length, transformed_request_bytes: result.body.length,
    droppedChars: result.info?.droppedChars, gateEstimate: result.info?.gateEval,
    live_model_recall_or_billing_verified: false});
}
await writeFile(join(out, "results.json"), JSON.stringify(results, null, 2) + "\n");
console.log(JSON.stringify(results, null, 2));

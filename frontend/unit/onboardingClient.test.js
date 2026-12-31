// What the candidate's page makes of the server's replies, and of replies that never arrive whole.
import test from "node:test";
import assert from "node:assert/strict";
import { request } from "../src/onboarding/client.js";

const reply = async (body, status = 200) => {
  globalThis.fetch = async () => (body instanceof Error ? Promise.reject(body) : new Response(body, { status }));
  try {
    return await request("/messages");
  } catch (e) {
    return [e.status, e.message];
  }
};
const cutOff = () =>
  new ReadableStream({
    start(stream) {
      stream.enqueue(new TextEncoder().encode('{"messages": [{"bo'));
      stream.error(new TypeError("terminated"));
    },
  });

test("a reply that was cut off is as good as none", async () => {
  const none = [0, "Couldn't reach the server. Check your connection and try again."];
  assert.deepEqual(await reply('{"messages": []}'), { messages: [] });
  assert.deepEqual(await reply(new TypeError("Failed to fetch")), none);
  assert.deepEqual(await reply(cutOff()), none);
  assert.deepEqual(await reply('{"messages": [{"bo'), none);
  assert.deepEqual(await reply(""), none);
});

test("a refusal says why, or something useful when it can't", async () => {
  assert.deepEqual(await reply('{"detail": "This link has expired."}', 403), [403, "This link has expired."]);
  assert.deepEqual(await reply('{"detail": {"message": "Some answers still need your attention.", "problems": {}}}', 422), [422, "Some answers still need your attention."]);
  assert.deepEqual(await reply("<html>Bad gateway</html>", 502), [502, "That didn't work. Please try again."]);
  assert.deepEqual(await reply("<html>Too large</html>", 413), [413, "This is too large to send."]);
});

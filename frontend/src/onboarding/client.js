// The onboarding page's own requests. It has a separate sign-in (a cookie only these paths
// receive), so a refusal here never touches an assessment or administrator session.
import { ApiError } from "../api.js";

const BASE = "/api/platform/onboarding";
const UNREACHABLE = "Couldn't reach the server. Check your connection and try again.";

const failure = (status, body) => {
  const detail = body?.detail;
  const message =
    typeof detail === "string"
      ? detail
      : detail?.message || (status === 413 ? "This is too large to send." : "That didn't work. Please try again.");
  return new ApiError(message, status, detail);
};

export async function request(path, { method = "GET", body, keepalive = false } = {}) {
  let response;
  try {
    response = await fetch(BASE + path, {
      method,
      keepalive,
      credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal: keepalive ? undefined : AbortSignal.timeout(30_000),
    });
  } catch {
    throw new ApiError(UNREACHABLE, 0);
  }
  const answer = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, answer);
  // Every reply has a body. One without was cut off on its way, which is as good as no reply.
  if (!answer) throw new ApiError(UNREACHABLE, 0);
  return answer;
}

// XMLHttpRequest rather than fetch: it reports upload progress. Returns { done: Promise, cancel }.
export function uploadDocument(fieldId, file, onProgress) {
  const xhr = new XMLHttpRequest();
  const done = new Promise((resolve, reject) => {
    xhr.open("POST", `${BASE}/files?field=${encodeURIComponent(fieldId)}`);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("X-File-Name", encodeURIComponent(file.name).slice(0, 400));
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      let body = {};
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        // a proxy's own error page: the status says enough
      }
      if (xhr.status === 201) resolve(body);
      else reject(failure(xhr.status, body));
    };
    xhr.onerror = () => reject(new ApiError("The upload was interrupted. Check your connection and try again.", 0));
    xhr.ontimeout = () => reject(new ApiError("The upload took too long. Try a smaller file or a better connection.", 0));
    xhr.onabort = () => reject(new ApiError("", -1));
    xhr.timeout = 180_000;
    xhr.send(file);
  });
  return { done, cancel: () => xhr.abort() };
}

export const documentUrl = (id) => `${BASE}/files/${id}`;

export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message);
    this.status = status;
    // The server's own detail: a list of field problems for a refused form, kept so a
    // form can show each one beside its field.
    this.detail = detail;
  }
}
// "phone" → "Phone", "roll_number" → "Roll number".
const fieldName = (loc) => {
  const name = (loc || []).slice(1).join(" › ").replaceAll("_", " ");
  return name ? name[0].toUpperCase() + name.slice(1) : "Request";
};
function describeProblems(detail) {
  return detail
    .map((x) =>
      x.type === "extra_forbidden"
        ? `${fieldName(x.loc)} is not accepted by this server, which may be running an older version. Ask an administrator to update it, then reload this page.`
        : x.type === "missing"
          ? `${fieldName(x.loc)} is required.`
          : // A rule about the whole request (such as one set per question) reads as its own sentence.
            x.type === "value_error" && (x.loc || []).length <= 1
            ? String(x.msg).replace(/^Value error, /, "")
            : `${fieldName(x.loc)}: ${x.msg}`,
    )
    .join(" ");
}
// Safe Exam Browser (when an assessment requires it) exposes a Config Key hash
// for this page through its JavaScript API; the server verifies it on every call.
function sebHeaders() {
  const security = window.SafeExamBrowser?.security;
  if (!security?.configKey) return {};
  return {
    "X-Walkwel-SEB-Config-Key-Hash": security.configKey,
    "X-Walkwel-SEB-Page-Url": location.href.split("#")[0],
  };
}
export const insideSafeExamBrowser = () =>
  Boolean(window.SafeExamBrowser) || /\bSEB\//.test(navigator.userAgent);
// A file (an uploaded CSV) is sent as it is; anything else as JSON.
const rawBody = (body) => body instanceof Blob || body instanceof ArrayBuffer;
export async function api(path, options = {}) {
  let response;
  const raw = rawBody(options.body);
  try {
    response = await fetch("/api/platform" + path, {
      credentials: "same-origin",
      ...options,
      signal:
        options.signal ||
        (options.keepalive ? undefined : AbortSignal.timeout(30_000)),
      headers: {
        ...(options.body
          ? { "Content-Type": raw ? "application/octet-stream" : "application/json" }
          : {}),
        ...sebHeaders(),
        ...options.headers,
      },
      body: options.body ? (raw ? options.body : JSON.stringify(options.body)) : undefined,
    });
  } catch (error) {
    throw new ApiError(
      error.name === "TimeoutError"
        ? "The server is taking longer than expected. Please retry; your saved work is retained."
        : "Could not reach the platform. Check your connection and try again.",
      0,
    );
  }
  let body;
  try {
    body = await response.json();
  } catch {
    body = {};
  }
  if (!response.ok) {
    if (
      response.status === 401 &&
      !["/session", "/admin/login", "/candidate/join"].includes(path)
    ) {
      window.dispatchEvent(new Event("walkwel-session-expired"));
    }
    const detail = body.detail;
    throw new ApiError(
      Array.isArray(detail)
        ? describeProblems(detail)
        : typeof detail === "string"
          ? detail
          : "The request could not be completed. Please try again.",
      response.status,
      detail,
    );
  }
  return body;
}
// Binary snapshot upload (JPEG body), outside the JSON helper.
export async function uploadSnapshot(kind, blob) {
  const response = await fetch(
    `/api/platform/candidate/proctor/media?kind=${encodeURIComponent(kind)}`,
    {
      method: "POST",
      credentials: "same-origin",
      headers: { "Content-Type": "image/jpeg", ...sebHeaders() },
      body: blob,
      signal: AbortSignal.timeout(30_000),
    },
  );
  if (!response.ok) throw new ApiError("Snapshot upload failed", response.status);
  return response.json();
}
export const langNames = { python: "Python", cpp: "C++", java: "Java", c: "C" };
export const millis = (value) =>
  typeof value === "number" ? value * 1000 : new Date(value).getTime();
export const date = (value) =>
  value
    ? new Date(millis(value)).toLocaleDateString("en-IN", {
        day: "numeric",
        month: "short",
        year: "numeric",
      })
    : "Any time";
export const time = (value) =>
  value
    ? new Date(millis(value)).toLocaleTimeString("en-IN", {
        hour: "2-digit",
        minute: "2-digit",
      })
    : "—";
export const localInput = (value) => {
  if (!value) return "";
  const d = new Date(millis(value));
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 16);
};
// A file the server prepares (the invigilation PDF), fetched rather than linked so the page can
// show that it is being prepared and say why it failed. Saved under the server's file name.
export async function downloadFile(path, fallbackName, timeout = 180_000) {
  let response;
  try {
    response = await fetch("/api/platform" + path, {
      credentials: "same-origin",
      headers: sebHeaders(),
      signal: AbortSignal.timeout(timeout),
    });
  } catch (error) {
    throw new ApiError(
      error.name === "TimeoutError"
        ? "The file is taking too long to prepare. Narrow the filters to fewer candidates and try again."
        : "Could not reach the platform. Check your connection and try again.",
      0,
    );
  }
  if (!response.ok) {
    if (response.status === 401) window.dispatchEvent(new Event("walkwel-session-expired"));
    let detail;
    try {
      detail = (await response.json()).detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError(
      typeof detail === "string" ? detail : "The file could not be prepared. Please try again.",
      response.status,
      detail,
    );
  }
  const blob = await response.blob();
  const named = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "");
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = named ? named[1] : fallbackName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  // Some browsers start the download after click() returns; keep the file until then.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
export const downloadJSON = (value, filename) => {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
};

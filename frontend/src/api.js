export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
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
export async function api(path, options = {}) {
  let response;
  try {
    response = await fetch("/api/platform" + path, {
      credentials: "same-origin",
      ...options,
      signal:
        options.signal ||
        (options.keepalive ? undefined : AbortSignal.timeout(30_000)),
      headers: {
        ...(options.body ? { "Content-Type": "application/json" } : {}),
        ...sebHeaders(),
        ...options.headers,
      },
      body: options.body ? JSON.stringify(options.body) : undefined,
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
        ? detail
            .map((x) => `${x.loc?.slice(1).join(".") || "Request"}: ${x.msg}`)
            .join("; ")
        : typeof detail === "string"
          ? detail
          : "The request could not be completed. Please try again.",
      response.status,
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

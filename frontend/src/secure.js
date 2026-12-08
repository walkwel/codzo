// Walkwel secure window: full screen + keyboard lock, break detection, clipboard
// policy, heartbeat and proctoring snapshots. The server is authoritative: it
// counts violations, runs the grace countdown and auto-submits on its own clock.
// This module only reports what the browser can observe and shows the warnings.
import { useEffect, useState } from "react";
import { api, uploadSnapshot } from "./api";

// The server sets the heartbeat pace (heartbeat_seconds): every 10 s while an
// administrator watches live or a grace countdown runs, otherwise up to every 30 s.
const HEARTBEAT_MS = 10_000;
const HEARTBEAT_JITTER_MS = 1_500;
const BLUR_DEBOUNCE_MS = 1_000;
const BREAKING = new Set([
  "fullscreen_exit",
  "tab_hidden",
  "window_blur",
  "screen_share_ended",
  "camera_ended",
  "multiple_displays",
]);

// What the attempt page shows from the server's view of an attempt; heartbeats and the
// attempt itself both carry these fields. The secure window tracks the lock itself.
function attemptKey({ status, deadline, flow, proctoring }) {
  const { violations, lock_open, ...rest } = flow || {};
  return JSON.stringify([status, deadline ?? null, rest, proctoring ?? null]);
}

export const CAPTURE_HTTPS_MESSAGE =
  "Camera and screen sharing require HTTPS when opening this assessment over a local network address. Ask your placement team for the HTTPS assessment link.";

function requireCapture(method, label) {
  if (!window.isSecureContext) {
    const error = new Error(CAPTURE_HTTPS_MESSAGE);
    error.name = "SecureContextError";
    throw error;
  }
  if (typeof navigator.mediaDevices?.[method] !== "function") {
    const error = new Error(`${label} is unavailable in this browser. Use a supported desktop version of Google Chrome or Microsoft Edge.`);
    error.name = "MediaCaptureUnsupportedError";
    throw error;
  }
}

export function detectEnvironment() {
  const data = navigator.userAgentData;
  const brands = (data?.brands || []).map((b) => b.brand);
  const ua = navigator.userAgent;
  const edge = brands.includes("Microsoft Edge") || /Edg\//.test(ua);
  const chrome = brands.includes("Google Chrome") || (/Chrome\//.test(ua) && !edge && !/OPR\//.test(ua));
  const firefox = /Firefox\//.test(ua);
  const safari = /Safari\//.test(ua) && !/Chrome\/|Chromium\//.test(ua);
  const mobile =
    data?.mobile === true ||
    /Android|iPhone|iPad|iPod|Mobile/i.test(ua) ||
    (navigator.maxTouchPoints > 1 && /Macintosh/.test(ua));
  return {
    browser: edge ? "Microsoft Edge" : chrome ? "Google Chrome" : firefox ? "Firefox" : safari ? "Safari" : brands.find((b) => !/Not.?A.?Brand/i.test(b)) || "Browser",
    chromium: edge || chrome || brands.some((b) => /Chromium/.test(b)),
    platform: data?.platform || navigator.platform || "",
    mobile,
    fullscreen: Boolean(document.fullscreenEnabled),
    keyboardLock: Boolean(navigator.keyboard?.lock),
    displaysExtended: typeof window.screen?.isExtended === "boolean" ? window.screen.isExtended : null,
    // getUserMedia/getDisplayMedia only exist in a secure context (HTTPS, or
    // http://localhost / http://127.0.0.1). Over plain HTTP on any other
    // address, navigator.mediaDevices itself is undefined.
    secureContext: Boolean(window.isSecureContext),
    camera: Boolean(navigator.mediaDevices?.getUserMedia),
    screenShare: Boolean(navigator.mediaDevices?.getDisplayMedia),
  };
}

// Without any prompt: false when the computer reports no camera at all, true when it
// lists one, null when the browser cannot tell. Device kinds are listed before any
// permission is granted (only their labels are hidden).
export async function hasCameraDevice() {
  try {
    if (!window.isSecureContext || typeof navigator.mediaDevices?.enumerateDevices !== "function") return null;
    const devices = await navigator.mediaDevices.enumerateDevices();
    return devices.some((device) => device.kind === "videoinput");
  } catch {
    return null;
  }
}

const live = (stream) => Boolean(stream?.getVideoTracks().some((t) => t.readyState === "live" && t.enabled));
const normalise = (text) => (text || "").replace(/\r\n/g, "\n").trim();

function videoFor(stream) {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.srcObject = stream;
  video.play().catch(() => {});
  return video;
}

async function frame(video, maxWidth, quality) {
  if (!video || video.readyState < 2 || !video.videoWidth) return null;
  const scale = Math.min(1, maxWidth / video.videoWidth);
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(video.videoWidth * scale);
  canvas.height = Math.round(video.videoHeight * scale);
  canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
  for (const q of [quality, quality - 0.15, quality - 0.3]) {
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", q));
    if (blob && blob.size < 240_000) return blob;
  }
  return null;
}

class SecureSession {
  constructor() {
    this.clientId = (crypto.randomUUID?.() || String(Math.random()).slice(2)).replace(/-/g, "");
    this.policy = null;
    this.active = false;
    this.camera = null;
    this.screen = null;
    this.cameraVideo = null;
    this.screenVideo = null;
    this.keyboardLocked = false;
    this.lock = null; // server lock payload {violations, max_violations, grace_seconds, open}
    this.offset = 0; // server clock minus local clock (ms)
    this.listeners = new Set();
    this.handlers = [];
    this.timers = [];
    this.heartbeatTimer = null;
    this.heartbeatDue = 0;
    this.heartbeatMs = HEARTBEAT_MS;
    this.attemptKey = null; // the attempt the page shows, as a heartbeat would describe it
    this.reportsChanges = false; // the server's heartbeat describes the attempt (newer servers)
    this.blurTimer = null;
    this.pending = new Map();
    this.internal = "";
    this.toast = null;
    this.live = false;
    this.messages = [];
    this.context = () => ({});
    this.onStatus = () => {};
    this.snapshotInterval = 60;
    this.channel = null;
    this.restoring = false;
  }

  subscribe(listener) {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  emit() {
    const view = this.view();
    this.listeners.forEach((listener) => listener(view));
  }

  view() {
    return {
      active: this.active,
      lock: this.lock,
      secure: this.secureState(),
      cameraLive: live(this.camera),
      // The camera was on and then stopped (unplugged, taken by another app).
      cameraDropped: Boolean(this.camera) && !live(this.camera),
      screenLive: live(this.screen),
      keyboardLocked: this.keyboardLocked,
      toast: this.toast,
      live: this.live,
      messages: this.messages,
      offset: this.offset,
      camera: this.camera,
    };
  }

  secureState() {
    const policy = this.policy || {};
    return {
      fullscreen: Boolean(document.fullscreenElement),
      visible: document.visibilityState === "visible",
      focused: document.hasFocus(),
      keyboard_lock: this.keyboardLocked,
      // An optional camera reports only once it was turned on: a computer without
      // one shows "no camera", not a camera that stopped.
      camera: policy.camera === "required" ? live(this.camera) : policy.camera === "optional" && this.camera ? live(this.camera) : null,
      screen: policy.screen === "required" ? live(this.screen) : null,
      displays_extended: typeof window.screen?.isExtended === "boolean" ? window.screen.isExtended : null,
    };
  }

  breakingKind() {
    const policy = this.policy || {};
    if (!policy.lockdown) return null;
    const s = this.secureState();
    if (!s.fullscreen) return "fullscreen_exit";
    if (!s.visible) return "tab_hidden";
    if (!s.focused) return "window_blur";
    if (policy.screen === "required" && !s.screen) return "screen_share_ended";
    if (policy.camera === "required" && !s.camera) return "camera_ended";
    if (policy.single_monitor && s.displays_extended === true) return "multiple_displays";
    return null;
  }

  // ---------------------------------------------------------------- devices

  async enableCamera() {
    if (live(this.camera)) return this.camera;
    requireCapture("getUserMedia", "Camera capture");
    const stream = await navigator.mediaDevices.getUserMedia({
      video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
      audio: false,
    });
    if (!live(stream)) {
      // A device held by another app can hand over a track that has already ended.
      stream.getTracks().forEach((t) => t.stop());
      const error = new Error("The camera did not start.");
      error.name = "NotReadableError";
      throw error;
    }
    this.camera = stream;
    this.cameraVideo = videoFor(stream);
    stream.getVideoTracks()[0].addEventListener("ended", () => {
      this.emit();
      if (!this.active) return;
      if (this.policy?.camera === "required") this.breakWindow("camera_ended", "The camera stopped");
      else if (this.policy?.camera === "optional") {
        // Optional camera: recorded for the placement team, never a countdown.
        this.send("camera_ended", "The camera stopped");
        this.notify("Your camera stopped. Turn it on again from the camera panel if you can.");
      }
    });
    this.emit();
    return stream;
  }

  // The camera is no longer part of this assessment: release it (and its light).
  // stop() does not fire "ended", so nothing is reported.
  disableCamera() {
    if (!this.camera) return;
    this.camera.getTracks().forEach((t) => t.stop());
    this.camera = this.cameraVideo = null;
    this.emit();
  }

  async enableScreen() {
    if (live(this.screen)) return this.screen;
    requireCapture("getDisplayMedia", "Screen sharing");
    const stream = await navigator.mediaDevices.getDisplayMedia({
      video: { displaySurface: "monitor", frameRate: { ideal: 1, max: 5 } },
      audio: false,
      monitorTypeSurfaces: "include",
      surfaceSwitching: "exclude",
      selfBrowserSurface: "exclude",
    });
    const track = stream.getVideoTracks()[0];
    if (track.getSettings().displaySurface && track.getSettings().displaySurface !== "monitor") {
      stream.getTracks().forEach((t) => t.stop());
      throw new Error("Share your entire screen, not a window or browser tab.");
    }
    this.screen = stream;
    this.screenVideo = videoFor(stream);
    track.addEventListener("ended", () => {
      this.emit();
      if (this.active) this.breakWindow("screen_share_ended", "Screen sharing stopped");
    });
    this.emit();
    return stream;
  }

  screenSurface() {
    return this.screen?.getVideoTracks()[0]?.getSettings().displaySurface || (live(this.screen) ? "monitor" : null);
  }

  async enterFullscreen() {
    if (!document.fullscreenElement) await document.documentElement.requestFullscreen({ navigationUI: "hide" });
    try {
      if (navigator.keyboard?.lock) {
        await navigator.keyboard.lock();
        this.keyboardLocked = true;
      }
    } catch {
      this.keyboardLocked = false;
    }
    this.emit();
  }

  // ---------------------------------------------------------------- lifecycle

  claimTab(attemptId) {
    // A second tab of the same attempt refuses to run (and is reported).
    return new Promise((resolve) => {
      try {
        this.channel?.close();
        this.channel = new BroadcastChannel(`walkwel-secure-${attemptId}`);
        let duplicate = false;
        this.channel.onmessage = (event) => {
          if (event.data?.type === "ping" && event.data.id !== this.clientId && this.active)
            this.channel.postMessage({ type: "pong", id: this.clientId });
          if (event.data?.type === "pong" && event.data.id !== this.clientId) duplicate = true;
        };
        this.channel.postMessage({ type: "ping", id: this.clientId });
        setTimeout(() => resolve(!duplicate), 350);
      } catch {
        resolve(true);
      }
    });
  }

  start(policy, { onStatus, context, initialLock, serverTime }) {
    this.policy = policy || {};
    this.onStatus = onStatus || (() => {});
    this.context = context || (() => ({}));
    this.lock = initialLock || this.lock;
    if (serverTime) this.offset = serverTime * 1000 - Date.now();
    this.snapshotInterval = Number(this.policy.snapshot_interval_seconds || 60);
    if (this.active) return this.emit();
    this.active = true;
    this.heartbeatMs = HEARTBEAT_MS;
    this.listen();
    this.heartbeat();
    this.timers.push(setInterval(() => this.flush(), 10_000));
    this.scheduleSnapshots(3_000);
    this.snapshot("identity");
    this.emit();
  }

  // The placement team can change one candidate's policy mid-test (for example,
  // continue without a camera) or relax the camera rule for everyone. The running
  // session follows it.
  setPolicy(policy) {
    if (!policy || !this.active) return;
    const before = JSON.stringify(this.policy || {});
    this.policy = policy;
    if (policy.camera === "off") this.disableCamera();
    if (JSON.stringify(policy) !== before) {
      this.scheduleSnapshots(1_000);
      this.emit();
    }
  }

  stop({ exit = true } = {}) {
    this.active = false;
    this.handlers.forEach(([target, type, handler, options]) => target.removeEventListener(type, handler, options));
    this.handlers = [];
    this.timers.forEach((t) => clearInterval(t) || clearTimeout(t));
    this.timers = [];
    clearTimeout(this.heartbeatTimer);
    this.heartbeatTimer = null;
    clearTimeout(this.blurTimer);
    clearTimeout(this.snapshotTimer);
    this.flush();
    [this.camera, this.screen].forEach((stream) => stream?.getTracks().forEach((t) => t.stop()));
    this.camera = this.screen = this.cameraVideo = this.screenVideo = null;
    try {
      navigator.keyboard?.unlock?.();
    } catch {}
    this.keyboardLocked = false;
    if (exit && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    this.channel?.close();
    this.channel = null;
    this.emit();
  }

  on(target, type, handler, options) {
    target.addEventListener(type, handler, options);
    this.handlers.push([target, type, handler, options]);
  }

  listen() {
    const policy = this.policy;
    this.on(document, "fullscreenchange", () => {
      if (!document.fullscreenElement) {
        this.keyboardLocked = false;
        this.breakWindow("fullscreen_exit", "Left full screen");
      } else this.tryRestore();
      this.emit();
    });
    this.on(document, "visibilitychange", () => {
      if (document.visibilityState === "hidden") this.breakWindow("tab_hidden", "Switched tab, minimised or locked the screen");
      else this.tryRestore();
      this.emit();
    });
    this.on(window, "blur", () => {
      clearTimeout(this.blurTimer);
      // Native permission prompts and quick focus flickers are not violations.
      this.blurTimer = setTimeout(() => {
        if (!document.hasFocus() && document.visibilityState === "visible")
          this.breakWindow("window_blur", "Focus moved to another window or application");
        this.emit();
      }, BLUR_DEBOUNCE_MS);
    });
    this.on(window, "focus", () => {
      clearTimeout(this.blurTimer);
      this.tryRestore();
      this.emit();
    });
    if (window.screen?.addEventListener)
      this.on(window.screen, "change", () => {
        if (policy.single_monitor && window.screen.isExtended) this.breakWindow("multiple_displays", "A second display was connected");
        this.emit();
      });
    this.on(window, "pagehide", () => this.send("page_unload", "The test page was closed or reloaded", true));
    this.on(window, "offline", () => this.note("offline", "Network connection lost"));
    this.on(window, "online", () => {
      this.note("online", "Network connection restored");
      this.heartbeat();
    });
    this.on(window, "keydown", (event) => this.keydown(event), true);
    this.on(window, "keyup", (event) => {
      if (event.key === "PrintScreen") {
        this.note("print_blocked", "Print Screen key");
        this.notify("Screenshots are not allowed during the assessment.");
      }
    }, true);
    this.on(window, "contextmenu", (event) => {
      event.preventDefault();
      this.note("context_menu_blocked", "Right-click");
    }, true);
    this.on(window, "beforeprint", () => this.note("print_blocked", "Print dialog"));
    this.on(window, "dragstart", (event) => {
      if (!this.inEditor(event.target)) event.preventDefault();
    }, true);
    this.on(window, "drop", (event) => {
      event.preventDefault();
      event.stopPropagation();
      this.note("external_paste_blocked", "Dropped content");
    }, true);
    this.on(window, "copy", (event) => this.copy(event, false));
    this.on(window, "cut", (event) => this.copy(event, true));
    this.on(window, "paste", (event) => this.paste(event), true);
    this.on(window, "copy", (event) => this.blockCopy(event), true);
    this.on(window, "cut", (event) => this.blockCopy(event), true);
  }

  inEditor(target) {
    return Boolean(target?.closest?.(".monaco-editor, .written-textarea"));
  }

  keydown(event) {
    const key = (event.key || "").toLowerCase();
    const ctrl = event.ctrlKey || event.metaKey;
    const block = (kind, detail, message) => {
      event.preventDefault();
      event.stopPropagation();
      this.note(kind, detail);
      if (message) this.notify(message);
    };
    if (event.key === "F12" || (ctrl && event.shiftKey && ["i", "j", "c", "k", "e", "m"].includes(key)) || (ctrl && key === "u"))
      return block("devtools_shortcut", `${ctrl ? "Ctrl+" : ""}${event.shiftKey ? "Shift+" : ""}${event.key}`, "Developer tools are disabled during the assessment.");
    const editor = this.inEditor(event.target);
    if (["f5", "f11", "f6", "f7", "f3", "browserback", "browserforward", "browserrefresh"].includes(key) ||
        (ctrl && ["r", "p", "s", "o", "n", "t", "w", "j", "tab", "pageup", "pagedown"].includes(key)) ||
        (ctrl && !editor && ["e", "k", "l", "h", "g", "d", "f"].includes(key)) ||
        (ctrl && /^[0-9]$/.test(key)) || (event.altKey && ["arrowleft", "arrowright", "home", "f4", "tab", "d"].includes(key)) ||
        key === "meta" || key === "os" || key === "contextmenu")
      return block("shortcut_blocked", `${ctrl ? "Ctrl+" : ""}${event.altKey ? "Alt+" : ""}${event.key}`);
    if (this.policy?.block_clipboard && ctrl && ["c", "x", "v", "a"].includes(key) && !this.inEditor(event.target))
      return block(key === "v" ? "external_paste_blocked" : "copy_blocked", `Ctrl+${event.key.toUpperCase()} outside the editor`,
                   "Copy and paste are disabled for questions.");
    if (event.key === "Escape" && document.fullscreenElement)
      this.notify("Holding Escape leaves the secure window and starts the auto-submit countdown.");
  }

  copy(event, cut) {
    if (!this.inEditor(event.target)) return;
    // Remember text copied inside the test so it can be pasted back in.
    const field = event.target.closest?.(".written-textarea");
    const text = field ? field.value.slice(field.selectionStart, field.selectionEnd) : event.clipboardData?.getData("text/plain");
    if (text) this.internal = normalise(text);
    if (cut && !text) this.internal = "";
  }

  blockCopy(event) {
    if (!this.policy?.block_clipboard || this.inEditor(event.target)) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    this.note(event.type === "cut" ? "cut_blocked" : "copy_blocked", "Question content");
  }

  paste(event) {
    if (!this.policy?.block_clipboard) return;
    const text = event.clipboardData?.getData("text/plain") || "";
    if (this.inEditor(event.target) && text && normalise(text) === this.internal) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    this.send("external_paste_blocked", `Blocked paste of ${text.length} characters`);
    this.notify("Pasting content from outside the assessment is disabled.");
  }

  notify(text) {
    this.toast = { text, at: Date.now() };
    this.emit();
    const shown = this.toast;
    setTimeout(() => {
      if (this.toast === shown) {
        this.toast = null;
        this.emit();
      }
    }, 3500);
  }

  // ---------------------------------------------------------------- server sync

  note(kind, detail) {
    const entry = this.pending.get(kind) || { count: 0, detail };
    entry.count += 1;
    entry.detail = detail;
    this.pending.set(kind, entry);
  }

  flush() {
    const items = [...this.pending.entries()];
    this.pending.clear();
    items.forEach(([kind, { count, detail }]) =>
      api("/candidate/secure/signal", { method: "POST", body: { kind, detail: detail || "", count }, keepalive: true }).catch(() => {}),
    );
  }

  async send(kind, detail, keepalive = false) {
    try {
      const result = await api("/candidate/secure/signal", { method: "POST", body: { kind, detail: detail || "" }, keepalive });
      this.apply(result);
      return result;
    } catch {
      return null;
    }
  }

  apply(result) {
    if (!result) return;
    if (result.server_time) this.offset = result.server_time * 1000 - Date.now();
    if (result.lock) this.lock = result.lock;
    if (result.status && result.status !== "in_progress") this.onStatus(result.status);
    this.hurryHeartbeat();
    this.emit();
  }

  // The attempt the page shows, so a heartbeat can tell when it is out of date.
  noteAttempt(attempt) {
    if (attempt?.flow) this.attemptKey = attemptKey(attempt);
  }

  breakWindow(kind, detail) {
    if (!this.active || !this.policy?.lockdown || !BREAKING.has(kind)) return;
    if (this.lock?.open) return; // one countdown at a time; the server ignores repeats too
    // Show the warning immediately with a local countdown until the server answers.
    this.lock = {
      ...(this.lock || {}),
      open: { kind, since: (Date.now() + this.offset) / 1000, deadline: (Date.now() + this.offset) / 1000 + Number(this.policy.grace_seconds || 15), pending: true },
    };
    this.hurryHeartbeat();
    this.emit();
    this.send(kind, detail);
  }

  async tryRestore() {
    if (!this.active || !this.lock?.open || this.restoring) return;
    if (this.breakingKind()) return;
    this.restoring = true;
    try {
      this.apply(await api("/candidate/secure/restore", { method: "POST", body: { secure: this.secureState() } }));
    } catch (error) {
      if (error.status !== 409) this.lock = { ...this.lock, open: null };
    } finally {
      this.restoring = false;
      this.emit();
    }
  }

  heartbeatDelay() {
    const pace = this.live || this.lock?.open ? HEARTBEAT_MS : this.heartbeatMs;
    return pace + Math.round(Math.random() * HEARTBEAT_JITTER_MS);
  }

  scheduleHeartbeat(delay = this.heartbeatDelay()) {
    clearTimeout(this.heartbeatTimer);
    if (!this.active) return;
    this.heartbeatDue = Date.now() + delay;
    this.heartbeatTimer = setTimeout(() => this.heartbeat(), delay);
  }

  // A grace countdown or a live view needs the fast pace now, not after the current wait.
  hurryHeartbeat() {
    if (this.active && (this.live || this.lock?.open) && this.heartbeatDue - Date.now() > HEARTBEAT_MS + HEARTBEAT_JITTER_MS)
      this.scheduleHeartbeat();
  }

  async heartbeat() {
    if (!this.active) return;
    // The next report is scheduled first, so a slow or stalled request never stops them.
    this.scheduleHeartbeat();
    const context = this.context() || {};
    try {
      const result = await api("/candidate/heartbeat", {
        method: "POST",
        body: { client_id: this.clientId, secure: this.secureState(), round: context.round || null,
                question: context.question ? String(context.question).slice(0, 64) : null,
                answered: Number.isFinite(context.answered) ? context.answered : null, online: navigator.onLine },
      });
      this.live = Boolean(result.live);
      const pace = Number(result.heartbeat_seconds);
      if (pace > 0) this.heartbeatMs = Math.min(60, Math.max(5, pace)) * 1000;
      const interval = Number(result.snapshot_interval || this.policy.snapshot_interval_seconds || 60);
      if (interval !== this.snapshotInterval) {
        this.snapshotInterval = interval;
        this.scheduleSnapshots(1_000);
      }
      if (result.messages?.length) {
        const seen = new Set(this.messages.map((m) => m.id));
        this.messages = [...this.messages, ...result.messages.filter((m) => !seen.has(m.id))];
      }
      // The page reloads the attempt only when the server's view of it has changed: a
      // round ended or opened, the deadline moved, or this candidate's policy changed.
      // An older server's heartbeat lacks the policy; the page then keeps reloading often.
      this.reportsChanges = "proctoring" in result && "heartbeat_seconds" in result;
      const key = result.flow && this.reportsChanges ? attemptKey(result) : null;
      const stale = key !== null && this.attemptKey !== null && key !== this.attemptKey;
      if (key !== null && this.attemptKey === null) this.attemptKey = key;
      this.apply(result);
      if (stale && result.status === "in_progress") {
        this.attemptKey = key;
        this.onStatus(result.status);
      }
      if (!this.breakingKind() && this.lock?.open) this.tryRestore();
    } catch {
      this.emit();
    }
  }

  acknowledge(id) {
    this.messages = this.messages.filter((m) => m.id !== id);
    this.emit();
    api(`/candidate/messages/${id}/ack`, { method: "POST" }).catch(() => {});
  }

  scheduleSnapshots(firstDelay) {
    clearTimeout(this.snapshotTimer);
    const policy = this.policy || {};
    // "optional" takes photos whenever the camera is on (snapshot() skips a missing one).
    const camera = policy.camera === "required" || policy.camera === "optional";
    if (!camera && policy.screen !== "required") return;
    const next = (delay) => {
      this.snapshotTimer = setTimeout(async () => {
        if (!this.active) return;
        if (camera) await this.snapshot("camera");
        if (policy.screen === "required") await this.snapshot("screen");
        // Jitter spreads 500 candidates' uploads across the interval.
        next(this.snapshotInterval * 1000 * (0.8 + Math.random() * 0.4));
      }, delay);
    };
    next(firstDelay);
  }

  async snapshot(kind) {
    try {
      // A stopped camera or screen share keeps its last frame; never send that.
      if (!live(kind === "screen" ? this.screen : this.camera)) return;
      const video = kind === "screen" ? this.screenVideo : this.cameraVideo;
      const blob = await frame(video, kind === "screen" ? 1280 : 320, kind === "screen" ? 0.6 : 0.72);
      if (blob) await uploadSnapshot(kind, blob);
    } catch {}
  }
}

export const secure = new SecureSession();

// Mutable context the heartbeat reports (round, current question, answered count).
export const secureContext = { round: null, question: null, answered: null };

// A faint tiled watermark (roll number and name) makes photos of questions traceable.
export function watermarkStyle(text) {
  if (!text) return undefined;
  const safe = String(text).replace(/[<>&"']/g, "");
  const svg = `<svg xmlns='http://www.w3.org/2000/svg' width='300' height='150'><text x='18' y='92' transform='rotate(-18 150 75)' fill='rgba(43,57,144,0.075)' font-family='DM Sans, Arial, sans-serif' font-size='13' font-weight='700'>${safe}</text></svg>`;
  return {
    backgroundImage: `url("data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}")`,
    backgroundRepeat: "repeat",
  };
}

export function useSecure() {
  const [view, setView] = useState(() => secure.view());
  useEffect(() => secure.subscribe(setView), []);
  return view;
}

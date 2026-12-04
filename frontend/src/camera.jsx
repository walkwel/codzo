import React, { useEffect, useRef, useState } from "react";
import { Camera, CameraOff, Eye, EyeOff, Loader2, RotateCcw } from "lucide-react";
import { secure, useSecure } from "./secure";

// Round layouts reserve room for the candidate's own camera preview. While a
// dock is mounted the secure layer hides its floating bubble, so the preview
// never covers questions, the palette legend or the editor.
const store = { docks: 0, hidden: readHidden(), listeners: new Set() };

function readHidden() {
  try {
    return localStorage.getItem("walkwel-camera-preview") === "hidden";
  } catch {
    return false;
  }
}

function emit() {
  store.listeners.forEach((listener) => listener({ docks: store.docks, hidden: store.hidden }));
}

function useStore() {
  const [state, setState] = useState({ docks: store.docks, hidden: store.hidden });
  useEffect(() => {
    store.listeners.add(setState);
    setState({ docks: store.docks, hidden: store.hidden });
    return () => store.listeners.delete(setState);
  }, []);
  return state;
}

export function useCameraDocked() {
  return useStore().docks > 0;
}

function togglePreview() {
  store.hidden = !store.hidden;
  try {
    localStorage.setItem("walkwel-camera-preview", store.hidden ? "hidden" : "shown");
  } catch {}
  emit();
}

function Preview({ stream }) {
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current && stream) {
      ref.current.srcObject = stream;
      ref.current.play?.().catch(() => {});
    }
  }, [stream]);
  return <video ref={ref} muted playsInline aria-hidden="true" />;
}

// variant "panel" sits in a round's dark side rail; "chip" sits in the header
// on narrow layouts where the rail is hidden. Hiding the preview never stops
// the camera: snapshots keep their own stream. With an optional camera a
// camera that stopped can be turned on again from the panel; it never locks
// the test.
export function CameraDock({ required, optional = false, variant = "panel" }) {
  const view = useSecure();
  const { hidden } = useStore();
  const [starting, setStarting] = useState(false);
  useEffect(() => {
    store.docks += 1;
    emit();
    return () => {
      store.docks -= 1;
      emit();
    };
  }, []);
  if (!required) return null;
  if (!view.cameraLive || !view.camera) {
    if (!optional || !view.cameraDropped || variant === "chip") return null;
    const restart = async () => {
      setStarting(true);
      try {
        await secure.enableCamera();
      } catch {
        secure.notify("Your camera could not start. You can carry on without it.");
      } finally {
        setStarting(false);
      }
    };
    return (
      <div className="camera-dock camera-dock-off">
        <div className="camera-dock-video">
          <CameraOff size={20} />
        </div>
        <div className="camera-dock-copy">
          <b>Camera off</b>
          <small>Turn it on again if you can</small>
        </div>
        <button className="camera-dock-toggle" onClick={restart} disabled={starting} aria-label="Turn camera on again" title="Turn camera on again">
          {starting ? <Loader2 size={15} className="spin" /> : <RotateCcw size={15} />}
        </button>
      </div>
    );
  }
  const label = hidden ? "Show my camera preview" : "Hide my camera preview";
  if (variant === "chip") {
    return (
      <button className={`camera-chip ${hidden ? "off" : ""}`} onClick={togglePreview} aria-label={label} title={label}>
        {hidden ? <Camera size={16} /> : <Preview stream={view.camera} />}
        <span className="rec-dot" />
      </button>
    );
  }
  return (
    <div className="camera-dock">
      <div className="camera-dock-video">
        {hidden ? <Camera size={20} /> : <Preview stream={view.camera} />}
        <span className="rec-dot" />
      </div>
      <div className="camera-dock-copy">
        <b>Camera on</b>
        <small>Stay in frame</small>
      </div>
      <button className="camera-dock-toggle" onClick={togglePreview} aria-label={label} title={label}>
        {hidden ? <Eye size={15} /> : <EyeOff size={15} />}
      </button>
    </div>
  );
}

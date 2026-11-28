import { useCallback, useRef, useState } from "react";

type Phase = "idle" | "sending" | "saved" | "error";
export function useTrainingUpload() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState("");
  const pending = useRef<string | null>(null);
  const sending = useRef(false);
  const retry = useCallback(async () => {
    if (!pending.current || sending.current) return;
    sending.current = true;
    setPhase("sending");
    try {
      if (!["127.0.0.1","localhost","[::1]"].includes(window.location.hostname))
        throw new Error("Abre el laboratorio en esta laptop para guardar la captura.");
      const response = await fetch("/api/v1/training/uploads", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: pending.current,
      });
      const result = await response.json();
      if (!response.ok || typeof result?.id !== "string")
        throw new Error(typeof result?.detail === "string" ? result.detail : "El servidor no confirmó el guardado.");
      pending.current = null;
      setPhase("saved");
      window.dispatchEvent(new CustomEvent("bci-training-saved", { detail: result.id }));
    } catch (e) {
      setPhase("error");
      setError(e instanceof Error ? e.message : "Error de conexión.");
    } finally {
      sending.current = false;
    }
  }, []);
  const submit = useCallback((payload: object) => {
    if (pending.current || sending.current) return;
    pending.current = JSON.stringify(payload);
    void retry();
  }, [retry]);
  const reset = () => { if (!pending.current) { setPhase("idle"); setError(""); } };
  return { phase, error, submit, retry, reset, pending: phase === "sending" || phase === "error" };
}

export function UploadStatus({ upload }: { upload: ReturnType<typeof useTrainingUpload> }) {
  if (upload.phase === "idle") return null;
  return <div className="training-meta" role="status">
    {upload.phase === "sending" && "Guardando la sesión en el backend local… Mantén esta pestaña abierta."}
    {upload.phase === "saved" && <>Sesión guardada. <a href="#sessions">Ver en Sessions</a></>}
    {upload.phase === "error" && <><p>La sesión sigue en esta pestaña. {upload.error}</p>
      <button type="button" className="button outline" onClick={() => void upload.retry()}>Reintentar envío</button></>}
  </div>;
}


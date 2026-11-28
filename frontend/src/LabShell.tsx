import { useEffect, useState, type ReactNode } from "react";

export const pages = {
  dashboard: ["Dashboard", "Panel de control", "Actividad de la banda y estado de las herramientas del laboratorio."],
  monitor: ["EEG Monitor", "Monitor EEG", "Inspecciona la señal frontal y la calidad de recepción."],
  attention: ["Attention Lab", "Laboratorio de atención", "Practica con la esfera o registra bloques de reposo y concentración."],
  blink: ["Blink Lab", "Laboratorio de parpadeos", "Registra ensayos de parpadeo y contrasta la instrucción con la respuesta."],
  analysis: ["EEG Analysis", "Análisis EEG", "Procesa las muestras de una sesión y revisa sus características."],
  calibration: ["Calibration", "Calibración", "Evalúa umbrales de atención con los bloques reservados para prueba."],
  simulator: ["BCI Simulator", "Simulador de vehículo", "Prueba atención, giros y parada en el circuito virtual."],
  sessions: ["Sessions", "Sesiones", "Consulta los resultados de los análisis guardados en esta laptop."],
} as const;
export type Page = keyof typeof pages;

const glyphs = {
  dashboard: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  monitor: "M2 12h4l3-7 5 14 3-9 2 2h3",
  attention: "M12 3a9 9 0 1 0 9 9 M12 7a5 5 0 1 0 5 5 M12 12l8-8 M16 4h4v4",
  blink: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
  analysis: "M3 3v17h18 M7 16v-4 M12 16V7 M17 16v-6",
  calibration: "M3 7h5m5 0h8 M3 17h11m5 0h2 M13 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z M19 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0z",
  simulator: "M3 15v-4l3-5h10l3 5 2 1v5h-2 M7 17h7 M4 11h14 M8 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z M19 17a2 2 0 1 1-4 0 2 2 0 0 1 4 0z",
  sessions: "M3 8V5h7l2 3h9v12H3z",
  cpu: "M6 6h12v12H6z M9 9h6v6H9z M9 3v3m6-3v3 M9 18v3m6-3v3 M3 9h3m-3 6h3 M18 9h3m-3 6h3",
  bluetooth: "M7 7l10 10-5 5V2l5 5L7 17",
  signal: "M4 19v-3m5 3v-7m5 7V8m5 11V4",
  arrow: "M5 12h14m-6-6 6 6-6 6",
  expand: "M6 18 18 6 M7 6h11v11",
  menu: "M3 6h18M3 12h18M3 18h18",
  pause: "M8 5v14m8-14v14",
  play: "M7 4l13 8-13 8z",
  close: "M5 5l14 14M19 5 5 19",
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0z M12 7v5l3 2",
  layers: "M12 3 2 8l10 5 10-5z M3 12l9 5 9-5 M3 16l9 5 9-5",
};
export function Icon({ name, size = 18 }: { name: keyof typeof glyphs; size?: number }) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={glyphs[name]} /></svg>;
}
function Mark() {
  return <svg width="40" height="40" viewBox="0 0 48 48" fill="none" aria-hidden="true"><rect width="48" height="48" rx="13" fill="#3be0cb"/><g stroke="#092426" strokeWidth="1.8"><ellipse cx="24" cy="24" rx="17" ry="7.4" transform="rotate(-45 24 24)"/><ellipse cx="24" cy="24" rx="17" ry="7.4" transform="rotate(45 24 24)"/></g><circle cx="24" cy="24" r="3.1" fill="#092426"/></svg>;
}
export function pageFromHash(): Page {
  const key = window.location.hash.slice(1);
  return Object.prototype.hasOwnProperty.call(pages, key) ? key as Page : "dashboard";
}
const groups: [string, Page[]][] = [
  ["MONITOREO", ["dashboard", "monitor"]],
  ["LABORATORIO", ["attention", "blink", "analysis", "calibration"]],
  ["OPERACIÓN", ["simulator", "sessions"]],
];
type ShellProps = { page: Page; navigate: (page: Page) => void; source: string; receiving: boolean; action: ReactNode; children: ReactNode };
export function LabShell({ page, navigate, source, receiving, action, children }: ShellProps) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const escape = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", escape);
    return () => window.removeEventListener("keydown", escape);
  }, [open]);
  return <div className="lab-layout">
    {open && <button className="shade" aria-label="Cerrar navegación" onClick={() => setOpen(false)} />}
    <aside className={`rail ${open ? "open" : ""}`} id="lab-navigation">
      <div className="lab-brand"><Mark/><div><strong>Neuro Robotics</strong><small>BCI LAB</small></div></div>
      <nav aria-label="Módulos del laboratorio">{groups.map(([name, keys]) => <div className="nav-group" key={name}><p>{name}</p>{keys.map(key => <a key={key} href={`#${key}`} aria-current={key === page ? "page" : undefined} onClick={e => { if (!e.ctrlKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); setOpen(false); navigate(key); } }}><Icon name={key}/>{pages[key][0]}{key === page && <i/>}</a>)}</div>)}</nav>
      <div className="rail-foot"><span className="terminal-glyph">›_</span><span>Estación local<small>Neuro Robotics Lab</small></span></div>
    </aside>
    <div className="lab-body">
      <header className="lab-bar"><div className="crumb"><button className="icon-button mobile-toggle" aria-label="Abrir navegación" aria-expanded={open} aria-controls="lab-navigation" onClick={() => setOpen(!open)}><Icon name="menu"/></button><Icon name="layers"/><span>Laboratorio</span><b>/</b><strong>{pages[page][0]}</strong></div><div className={receiving ? "source-badge" : "source-badge inactive"}><i/>{source}</div></header>
      <main className="lab-main"><div className="lab-intro"><div><h1>{pages[page][1]}</h1><p>{pages[page][2]}</p></div>{action}</div>{children}</main>
    </div>
  </div>;
}


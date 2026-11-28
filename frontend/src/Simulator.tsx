import { useEffect, useRef } from "react";
import type { Snapshot } from "./types";

interface Props {
  snapshot: Snapshot;
  showObstacles: boolean;
  resetKey: number;
  onCollision: (colliding: boolean) => void;
}

const WIDTH = 1000;
const HEIGHT = 560;
const START = { x: 115, y: 280, heading: 0 };
const OBSTACLES = [
  { x: 445, y: 280, radius: 31 },
  { x: 690, y: 160, radius: 26 },
];

function drawScene(
  ctx: CanvasRenderingContext2D,
  car: { x: number; y: number; heading: number },
  trail: { x: number; y: number }[],
  showObstacles: boolean,
  collision: boolean,
) {
  ctx.clearRect(0, 0, WIDTH, HEIGHT);
  ctx.fillStyle = "#0b1a28";
  ctx.fillRect(0, 0, WIDTH, HEIGHT);

  ctx.strokeStyle = "rgba(92, 141, 163, .09)";
  ctx.lineWidth = 1;
  for (let x = 0; x <= WIDTH; x += 40) {
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, HEIGHT); ctx.stroke();
  }
  for (let y = 0; y <= HEIGHT; y += 40) {
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(WIDTH, y); ctx.stroke();
  }

  ctx.fillStyle = "#142b3b";
  ctx.beginPath(); ctx.roundRect(48, 63, 904, 434, 28); ctx.fill();
  ctx.strokeStyle = "#315369";
  ctx.lineWidth = 3;
  ctx.setLineDash([14, 12]);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.strokeStyle = "rgba(87, 195, 213, .18)";
  ctx.lineWidth = 2;
  ctx.setLineDash([8, 16]);
  ctx.beginPath(); ctx.moveTo(110, 280); ctx.lineTo(900, 280); ctx.stroke();
  ctx.setLineDash([]);

  ctx.fillStyle = "#9ab5c4";
  ctx.font = "600 15px system-ui, sans-serif";
  ctx.fillText("INICIO", 75, 116);
  ctx.fillText("META", 870, 116);
  ctx.fillStyle = "rgba(76, 206, 195, .15)";
  ctx.fillRect(872, 80, 30, 398);
  for (let row = 0; row < 10; row++) {
    ctx.fillStyle = row % 2 ? "#48b7ae" : "#daf7ec";
    ctx.fillRect(872, 80 + row * 40, 15, 20);
    ctx.fillStyle = row % 2 ? "#daf7ec" : "#48b7ae";
    ctx.fillRect(887, 100 + row * 40, 15, 20);
  }

  if (showObstacles) {
    for (const obstacle of OBSTACLES) {
      ctx.fillStyle = "rgba(247, 136, 101, .11)";
      ctx.beginPath(); ctx.arc(obstacle.x, obstacle.y, obstacle.radius + 13, 0, Math.PI * 2); ctx.fill();
      ctx.fillStyle = "#e47a62";
      ctx.beginPath(); ctx.arc(obstacle.x, obstacle.y, obstacle.radius, 0, Math.PI * 2); ctx.fill();
      ctx.strokeStyle = "#ffd2b8";
      ctx.lineWidth = 3;
      ctx.beginPath(); ctx.arc(obstacle.x, obstacle.y, obstacle.radius - 8, 0, Math.PI * 2); ctx.stroke();
    }
  }

  if (trail.length > 1) {
    ctx.strokeStyle = "rgba(83, 215, 199, .55)";
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(trail[0].x, trail[0].y);
    for (const point of trail.slice(1)) ctx.lineTo(point.x, point.y);
    ctx.stroke();
  }

  ctx.save();
  ctx.translate(car.x, car.y);
  ctx.rotate(car.heading);
  ctx.shadowColor = collision ? "#f48366" : "#5bf1d7";
  ctx.shadowBlur = 28;
  ctx.fillStyle = collision ? "#f48366" : "#52d7c5";
  ctx.beginPath(); ctx.roundRect(-26, -16, 52, 32, 9); ctx.fill();
  ctx.shadowBlur = 0;
  ctx.fillStyle = "#0a2632";
  ctx.beginPath(); ctx.roundRect(-7, -12, 21, 24, 5); ctx.fill();
  ctx.fillStyle = "#eafff8";
  ctx.beginPath(); ctx.moveTo(29, 0); ctx.lineTo(17, -7); ctx.lineTo(17, 7); ctx.closePath(); ctx.fill();
  ctx.fillStyle = "#07131f";
  ctx.fillRect(-18, -20, 12, 5); ctx.fillRect(8, -20, 12, 5);
  ctx.fillRect(-18, 15, 12, 5); ctx.fillRect(8, 15, 12, 5);
  ctx.restore();

  if (collision) {
    ctx.fillStyle = "rgba(7, 19, 31, .82)";
    ctx.beginPath(); ctx.roundRect(290, 238, 420, 83, 12); ctx.fill();
    ctx.fillStyle = "#ffc1ad";
    ctx.font = "700 21px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("COLISIÓN VIRTUAL · REINICIA EL CARRO", 500, 288);
    ctx.textAlign = "start";
  }
}

export default function Simulator({ snapshot, showObstacles, resetKey, onCollision }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const snapshotRef = useRef(snapshot);
  const obstaclesRef = useRef(showObstacles);
  const carRef = useRef({ ...START });
  const trailRef = useRef([{ x: START.x, y: START.y }]);
  const collisionRef = useRef(false);
  const lastEventIdRef = useRef<number | null>(null);
  const previousBlinkRef = useRef<Snapshot["blink_event"]>(null);

  useEffect(() => {
    snapshotRef.current = snapshot;
    const event = snapshot.blink_event;
    if (event) {
      const isNew = snapshot.event_id != null
        ? snapshot.event_id !== lastEventIdRef.current
        : event !== previousBlinkRef.current;
      if (isNew && snapshot.armed && !snapshot.safety_stop && !collisionRef.current) {
        carRef.current.heading += event === "SINGLE" ? -Math.PI / 2 : Math.PI / 2;
        lastEventIdRef.current = snapshot.event_id ?? null;
      }
    }
    previousBlinkRef.current = event;
  }, [snapshot]);

  useEffect(() => { obstaclesRef.current = showObstacles; }, [showObstacles]);

  useEffect(() => {
    carRef.current = { ...START };
    trailRef.current = [{ x: START.x, y: START.y }];
    collisionRef.current = false;
    onCollision(false);
  }, [resetKey, onCollision]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!ctx) return;
    let frame = 0;
    let last = performance.now();
    let trailClock = 0;
    const animate = (now: number) => {
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;
      const current = snapshotRef.current;
      if (current.armed && !current.safety_stop && current.command === "FORWARD" && !collisionRef.current) {
        const car = carRef.current;
        const nextX = car.x + Math.cos(car.heading) * 125 * dt;
        const nextY = car.y + Math.sin(car.heading) * 125 * dt;
        const out = nextX < 75 || nextX > 925 || nextY < 90 || nextY > 470;
        const hit = obstaclesRef.current && OBSTACLES.some((o) => Math.hypot(nextX - o.x, nextY - o.y) < o.radius + 24);
        if (out || hit) {
          collisionRef.current = true;
          onCollision(true);
        } else {
          car.x = nextX; car.y = nextY;
          trailClock += dt;
          if (trailClock > 0.08) {
            trailRef.current.push({ x: car.x, y: car.y });
            if (trailRef.current.length > 350) trailRef.current.shift();
            trailClock = 0;
          }
        }
      }
      drawScene(ctx, carRef.current, trailRef.current, obstaclesRef.current, collisionRef.current);
      frame = requestAnimationFrame(animate);
    };
    frame = requestAnimationFrame(animate);
    return () => cancelAnimationFrame(frame);
  }, [onCollision]);

  return <canvas ref={canvasRef} width={WIDTH} height={HEIGHT} className="sim-canvas" role="img" aria-label="Pista virtual 2D con carro, obstáculos y meta" />;
}

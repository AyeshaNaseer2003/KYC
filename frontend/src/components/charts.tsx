// Dependency-free SVG charts for the admin dashboard.
// Mark specs: columns <= 24px with a 4px rounded data end, 2px surface gaps
// between stacked segments, hairline grid, text in text inks (never series colour),
// legend + per-column tooltip + table view so no value depends on hover or colour.

import { useEffect, useRef, useState, type CSSProperties } from "react";

import type { DailyCount } from "../api/types";
import { formatCount, formatDate, humanizeCode, niceMax } from "../lib/format";

const OUTCOMES = [
  { key: "verified", label: "Verified", color: "var(--status-good)" },
  { key: "manual_review", label: "Manual review", color: "var(--status-warning)" },
  { key: "rejected", label: "Rejected", color: "var(--status-critical)" },
  { key: "error", label: "Error", color: "var(--status-serious)" },
] as const;

type OutcomeKey = (typeof OUTCOMES)[number]["key"];

/** Rectangle with only the top corners rounded (data end), square at the baseline. */
function roundedTop(x: number, y: number, w: number, h: number, r: number): string {
  const radius = Math.min(r, h, w / 2);
  return [
    `M${x},${y + h}`,
    `V${y + radius}`,
    `Q${x},${y} ${x + radius},${y}`,
    `H${x + w - radius}`,
    `Q${x + w},${y} ${x + w},${y + radius}`,
    `V${y + h}`,
    "Z",
  ].join(" ");
}

/** Keep the tooltip inside the card: anchor it left/right near the edges. */
function tooltipPosition(fraction: number): CSSProperties {
  const shift = fraction > 0.8 ? "-100%" : fraction < 0.2 ? "0%" : "-50%";
  return { left: `${fraction * 100}%`, transform: `translateX(${shift})` };
}

/** Width of an element in CSS pixels, kept up to date, so SVG text stays at its real size. */
function useWidth<T extends HTMLElement>(fallback: number) {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(fallback);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.max(280, Math.round(entry.contentRect.width))));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width] as const;
}

function shortDay(iso: string): string {
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
}

export function DailyOutcomesChart({ data }: { data: DailyCount[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [showTable, setShowTable] = useState(false);
  const [canvasRef, W] = useWidth<HTMLDivElement>(720);

  const H = 220;
  const pad = { top: 12, right: 8, bottom: 28, left: 32 };
  const plotW = W - pad.left - pad.right;
  const plotH = H - pad.top - pad.bottom;
  const totals = data.map((d) => OUTCOMES.reduce((sum, o) => sum + d[o.key], 0));
  // Counts are whole numbers, so the axis never shows a fractional tick such as 0.5.
  const yMax = niceMax(Math.max(2, ...totals));
  const band = plotW / Math.max(1, data.length);
  const barW = Math.min(24, band * 0.6);
  const y = (v: number) => pad.top + plotH - (v / yMax) * plotH;
  const ticks = Number.isInteger(yMax / 2) ? [0, yMax / 2, yMax] : [0, yMax];
  const labelEvery = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor(plotW / 64))));

  return (
    <div className="chart">
      <div className="chart-toolbar">
        <ul className="legend" aria-label="Legend">
          {OUTCOMES.map((o) => (
            <li key={o.key}>
              <span className="legend-swatch" style={{ background: o.color }} aria-hidden="true" />
              {o.label}
            </li>
          ))}
        </ul>
        <button type="button" className="btn btn-secondary btn-small" onClick={() => setShowTable((s) => !s)}>
          {showTable ? "Show chart" : "Show table"}
        </button>
      </div>

      {showTable ? (
        <table className="table compact">
          <thead>
            <tr>
              <th>Date</th>
              {OUTCOMES.map((o) => (
                <th key={o.key} className="num">
                  {o.label}
                </th>
              ))}
              <th className="num">Total</th>
            </tr>
          </thead>
          <tbody>
            {data.map((d, i) => (
              <tr key={d.date}>
                <td>{formatDate(d.date)}</td>
                {OUTCOMES.map((o) => (
                  <td key={o.key} className="num">
                    {d[o.key]}
                  </td>
                ))}
                <td className="num">{totals[i]}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="chart-canvas" ref={canvasRef}>
          <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Daily verification outcomes, stacked by result">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={pad.left} x2={W - pad.right} y1={y(t)} y2={y(t)} className={t === 0 ? "axis" : "grid"} />
                <text x={pad.left - 8} y={y(t)} className="tick" textAnchor="end" dominantBaseline="middle">
                  {formatCount(t)}
                </text>
              </g>
            ))}
            {data.map((d, i) => {
              const cx = pad.left + band * i + band / 2;
              let base = 0;
              const present = OUTCOMES.filter((o) => d[o.key] > 0);
              return (
                <g key={d.date}>
                  {present.map((o, k) => {
                    const v = d[o.key as OutcomeKey];
                    const top = y(base + v);
                    const bottom = y(base);
                    base += v;
                    const gap = k > 0 ? 2 : 0; // surface gap between stacked segments
                    const h = Math.max(1, bottom - top - gap);
                    const isTop = k === present.length - 1;
                    return isTop ? (
                      <path key={o.key} d={roundedTop(cx - barW / 2, top, barW, h, 4)} fill={o.color} />
                    ) : (
                      <rect key={o.key} x={cx - barW / 2} y={top} width={barW} height={h} fill={o.color} />
                    );
                  })}
                  {i % labelEvery === 0 && (
                    <text x={cx} y={H - 8} className="tick" textAnchor="middle">
                      {shortDay(d.date)}
                    </text>
                  )}
                  <rect
                    x={cx - band / 2}
                    y={pad.top}
                    width={band}
                    height={plotH}
                    className={`hit ${hover === i ? "hit-active" : ""}`}
                    tabIndex={0}
                    aria-label={`${formatDate(d.date)}: ${OUTCOMES.map((o) => `${o.label} ${d[o.key]}`).join(", ")}`}
                    onPointerEnter={() => setHover(i)}
                    onPointerLeave={() => setHover(null)}
                    onFocus={() => setHover(i)}
                    onBlur={() => setHover(null)}
                  />
                </g>
              );
            })}
          </svg>
          {hover !== null && data[hover] && (
            <div
              className="chart-tooltip"
              style={tooltipPosition((pad.left + band * hover + band / 2) / W)}
              role="tooltip"
            >
              <div className="tooltip-title">{formatDate(data[hover].date)}</div>
              {OUTCOMES.map((o) => (
                <div key={o.key} className="tooltip-row">
                  <span className="line-key" style={{ background: o.color }} aria-hidden="true" />
                  <strong>{data[hover][o.key]}</strong>
                  <span className="muted">{o.label}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function TopFlagsChart({ flags }: { flags: { code: string; count: number }[] }) {
  if (!flags.length) return <p className="muted">No fraud signals raised yet.</p>;
  const max = niceMax(Math.max(...flags.map((f) => f.count)));
  return (
    <ul className="hbar-list" aria-label="Most frequent fraud signals">
      {flags.map((flag) => (
        <li key={flag.code} title={`${humanizeCode(flag.code)}: ${flag.count}`}>
          <span className="hbar-head">
            <span className="hbar-label">{humanizeCode(flag.code)}</span>
            <span className="hbar-value">{formatCount(flag.count)}</span>
          </span>
          <span className="hbar-track">
            <span className="hbar-fill" style={{ width: `${(flag.count / max) * 100}%` }} />
          </span>
        </li>
      ))}
    </ul>
  );
}

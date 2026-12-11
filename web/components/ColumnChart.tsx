"use client";
import { useState } from "react";

/** Single-series column chart (no legend: one series). Rounded data-ends anchored to the baseline,
 *  2px gaps, recessive axis, tap/hover tooltip, and a hidden table view for screen readers.
 *  Missing values (null) render as a gap with a "no data" tooltip, never as zero. */
export default function ColumnChart({
  data,
  label,
  height = 120,
  format = (v: number) => v.toLocaleString("en-US"),
  highlight,
}: {
  data: { x: string; y: number | null; tip?: string }[];
  label: string;
  height?: number;
  format?: (v: number) => string;
  highlight?: (i: number) => boolean;
}) {
  const [hover, setHover] = useState<number | null>(null);
  const vals = data.map((d) => d.y ?? 0);
  const max = Math.max(...vals, 1);
  const W = 100 / Math.max(data.length, 1);
  const peak = vals.indexOf(Math.max(...vals));
  return (
    <figure className="cchart" aria-label={label}>
      <div className="cplot" style={{ height }} onMouseLeave={() => setHover(null)}>
        <div className="cmax">{format(max)}</div>
        {data.map((d, i) => {
          const h = d.y === null ? 0 : Math.max(2, (d.y / max) * (height - 18));
          const on = hover === i;
          return (
            <button
              key={i}
              type="button"
              className="ccol"
              style={{ width: `${W}%` }}
              onMouseEnter={() => setHover(i)}
              onFocus={() => setHover(i)}
              onClick={() => setHover(on ? null : i)}
              aria-label={`${d.x}: ${d.y === null ? "no data" : format(d.y)}`}
            >
              <span
                className={"cbar" + (highlight?.(i) ? " hl" : "") + (on ? " on" : "") + (d.y === null ? " none" : "")}
                style={{ height: h }}
              />
            </button>
          );
        })}
        {hover !== null && (
          <div className="ctip" style={{ left: `${Math.min(80, Math.max(0, (hover + 0.5) * W - 10))}%` }}>
            <strong>{data[hover].y === null ? "No data" : format(data[hover].y as number)}</strong>
            <span>{data[hover].tip || data[hover].x}</span>
          </div>
        )}
      </div>
      <div className="caxis">
        <span>{data[0]?.x}</span>
        {data.length > 2 && peak > 0 && peak < data.length - 1 && <span className="mid">peak {data[peak]?.x}</span>}
        <span>{data[data.length - 1]?.x}</span>
      </div>
      <table className="sr-only">
        <caption>{label}</caption>
        <tbody>
          {data.map((d, i) => (
            <tr key={i}>
              <th>{d.x}</th>
              <td>{d.y === null ? "no data" : format(d.y)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

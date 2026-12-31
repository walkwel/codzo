// The town the joining day happens in, with Walkwel's office in the middle. Only a picture:
// it says nothing the page doesn't also say in words.
import React, { useId } from "react";

// One window is a cell of 18 by 22, so buildings are counted in windows: [first column, columns, floors].
const W = 18,
  H = 22,
  GROUND = 200;
// The middle of town is 88 columns wide. Past both ends the other end's streets go on, so a wide
// screen shows more of the town and not bigger houses.
const TOWN = 88,
  MORE = 33;
const around = (list) => [...list.filter(([x]) => x >= TOWN - MORE).map(([x, ...size]) => [x - TOWN, ...size]), ...list, ...list.filter(([x]) => x < MORE).map(([x, ...size]) => [x + TOWN, ...size])];
const FAR = around([[1, 4, 6], [6, 3, 8], [10, 4, 5], [14, 3, 8], [18, 5, 6], [24, 3, 7], [28, 4, 5], [56, 4, 5], [60, 3, 8], [64, 5, 6], [69, 4, 8], [74, 3, 6], [78, 4, 7], [83, 4, 5]]);
const NEAR = around([[0, 4, 3], [4, 3, 5], [7, 5, 2], [12, 3, 6], [15, 6, 3], [21, 4, 5], [25, 4, 2], [29, 4, 4], [55, 4, 3], [59, 2, 5], [61, 6, 2], [67, 3, 6], [70, 5, 3], [75, 4, 5], [79, 6, 2], [85, 3, 4]]);
const OFFICE = [37, 14, 6];
const TREES = [-472, -378, -160, 120, 214, 460, 610, 640, 944, 974, 1112, 1206, 1424, 1704, 1798, 2044];
const LIT = [[0, 0], [2, 0], [1, 1], [0, 2], [2, 2]]; // which of nine windows have someone in

const box = ([column, columns, floors]) => ({ x: column * W, y: GROUND - 8 - floors * H, width: columns * W, height: floors * H + 8 });
const glass = (building) => ({ ...box(building), height: building[2] * H }); // no windows at street level
const panes = (cells) => cells.map(([x, y]) => <rect key={`${x}${y}`} x={x * W + 6} y={y * H + 7} width="6" height="9" rx="1" />);
const EVERY = [0, 1, 2].flatMap((x) => [0, 1, 2].map((y) => [x, y]));

// `lights` is how many of the windows glow, from 0 to 1; `sign` is the colour of the name on the roof.
export default function Skyline({ lights = 1, sign }) {
  const id = useId().replace(/\W/g, "");
  const office = box(OFFICE);
  const tile = { width: W * 3, height: H * 3, patternUnits: "userSpaceOnUse", patternTransform: `translate(0 ${GROUND - 8 - H * 9})` };
  return (
    <svg className="jd-skyline" viewBox={`${-MORE * W} 0 ${(TOWN + MORE * 2) * W} ${GROUND}`} preserveAspectRatio="xMidYMax slice" aria-hidden="true" focusable="false">
      <defs>
        <pattern id={`dark${id}`} {...tile}>
          <g fill="#9d9af6" fillOpacity="0.2">
            {panes(EVERY)}
          </g>
        </pattern>
        <pattern id={`lit${id}`} {...tile}>
          <g fill="#ffd98a">{panes(LIT)}</g>
        </pattern>
      </defs>
      <g fill="#26307f" fillOpacity="0.55">
        {FAR.map((b, i) => (
          <rect key={i} {...box(b)} />
        ))}
      </g>
      <g fill="#0f1645">
        {NEAR.map((b, i) => (
          <rect key={i} {...box(b)} />
        ))}
        <rect x={-MORE * W} y={GROUND - 8} width={(TOWN + MORE * 2) * W} height="8" />
      </g>
      {["dark", "lit"].map((name) => (
        <g key={name} fill={`url(#${name}${id})`} opacity={name === "lit" ? lights : 1}>
          {NEAR.map((b, i) => (
            <rect key={i} {...glass(b)} />
          ))}
        </g>
      ))}
      {TREES.map((x, i) => (
        <g key={x}>
          <rect x={x - 2} y={GROUND - 30} width="4" height="24" fill="#0f1645" />
          <ellipse cx={x} cy={GROUND - 36 - (i % 2) * 5} rx="13" ry={16 + (i % 2) * 4} fill={i % 2 ? "#17645f" : "#1f7a70"} />
        </g>
      ))}
      <g>
        <rect {...office} rx="5" fill="#2b3990" />
        <rect x={office.x} y={office.y} width={office.width} height="7" rx="3" fill="#eacb86" />
        <rect {...glass(OFFICE)} fill={`url(#dark${id})`} />
        <rect {...glass(OFFICE)} fill={`url(#lit${id})`} opacity={0.35 + lights * 0.65} />
        <rect x={office.x + office.width / 2 - 27} y={GROUND - 42} width="54" height="42" rx="4" fill="#0f1645" />
        <rect x={office.x + office.width / 2 - 21} y={GROUND - 36} width="19" height="36" rx="2" fill="#ffd98a" />
        <rect x={office.x + office.width / 2 + 2} y={GROUND - 36} width="19" height="36" rx="2" fill="#ffd98a" />
        {sign && (
          <text x={office.x + office.width / 2} y={office.y - 10} textAnchor="middle" fill={sign} fontFamily="Manrope, sans-serif" fontSize="29" fontWeight="800" letterSpacing="1">
            Walkwel
          </text>
        )}
      </g>
    </svg>
  );
}

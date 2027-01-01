import { el, icon, svg } from "./common.js";

const SCENERY = [
  ["hill", -330, 0.9],
  ["van", -155, 0.7],
  ["tent", -60, 0.8],
  ["tree", 35, 0.8],
  ["tree", 120, 0.7],
  ["tree", 225, 0.85],
  ["hill", 345, 0.8],
];

export function magpie(flight) {
  const path = (d, fill, className) => svg("path", { d, fill, ...(className && { class: className }) });
  return svg(
    "svg",
    { class: `hovering-magpie${flight === "circles" ? " is-circling" : ""}`, viewBox: "0 0 96 80", "aria-hidden": "true" },
    path("M46 40C40 24 44 10 58 2c4 12 4 26-2 38z", "#2c4a86", "far-wing"),
    path("M42 43L4 30c-5-1-6 6-1 8l36 19z", "#2c4a86"),
    path("M41 50L5 37c-3 0-4 3-1 4l36 16z", "#2b2a33"),
    path("M34 48c4-12 16-17 28-15 6-9 20-8 22 3 1 8-6 11-10 16-6 9-16 13-26 10-8-2-14-7-14-14z", "#2b2a33"),
    path("M42 56c8 4 22 2 28-6 2 8-6 15-15 14-6 0-11-4-13-8z", "#fffaf0"),
    path("M83 33l12 7-12 2z", "#2b2a33"),
    svg("circle", { cx: 76, cy: 33, r: 2.6, fill: "#fffaf0" }),
    svg(
      "g",
      { class: "near-wing" },
      path("M40 44C30 30 28 14 36 0c12 8 22 22 22 38-4 8-12 10-18 6z", "#3f66b0"),
      path("M41 43c-3-9-3-18 0-26 7 7 12 15 13 23-4 5-9 6-13 3z", "#fffaf0"),
    ),
  );
}

export function roadStop({ step, words, status, look, hash, onclick }, { about, magpie: flight, id }) {
  const inside = [
    icon(`stop-${step}`),
    el("b", {}, words, about && el("span", { className: "unseen" }, ` of ${about}`)),
    el("small", { className: look ? `is-${look}` : "" }, status),
    flight && magpie(flight),
  ];
  const [tag, props] = hash
    ? ["a", { id, className: "stop", href: hash }]
    : onclick
      ? ["button", { id, type: "button", className: "stop", onclick }]
      : ["span", { className: "stop is-not-ready" }];
  const stop = el(tag, props, ...inside);
  return el("li", { ariaCurrent: flight ? "step" : null }, stop);
}

export const road = (stops, label, className = "road") => el("ol", { className, ariaLabel: label }, ...stops);

export const landscape = () =>
  svg(
    "svg",
    { class: "landscape", viewBox: "-480 -100 960 120", "aria-hidden": "true" },
    ...SCENERY.map(([name, x, scale]) => svg("use", { href: `#land-${name}`, transform: `translate(${x} 0) scale(${scale})` })),
  );

import { area, type Shape } from "./shapes.js";

const shapes: Shape[] = [
  { kind: "circle", r: 1 },
  { kind: "square", side: 2 },
];

export const total: number = shapes.reduce((sum, s) => sum + area(s), 0);

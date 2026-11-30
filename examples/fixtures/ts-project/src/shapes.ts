export type Shape = { kind: "circle"; r: number } | { kind: "square"; side: number };

export function area(s: Shape): number {
  switch (s.kind) {
    case "circle":
      return Math.PI * s.r * s.r;
    case "square":
      return s.side * s.side;
  }
}

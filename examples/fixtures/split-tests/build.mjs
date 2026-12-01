import { mkdirSync, writeFileSync } from "node:fs";
import { greet } from "./src/greet.mjs";

mkdirSync(new URL("./dist/", import.meta.url), { recursive: true });
writeFileSync(new URL("./dist/index.html", import.meta.url), `<h1>${greet("world")}</h1>\n`);

import { readFile, writeFile } from "node:fs/promises";
const tokens = JSON.parse(
  await readFile(
    new URL("../../../design/tokens.json", import.meta.url),
    "utf8",
  ),
);
const lines = [];
const kebab = (value) => value.replace(/[A-Z]/g, (c) => "-" + c.toLowerCase());
for (const [name, value] of Object.entries(tokens.color))
  lines.push(`  --da-color-${kebab(name)}: ${value};`);
for (const name of ["body", "heading"])
  lines.push(
    `  --da-font-${name}: "${tokens.font[name]}", system-ui, sans-serif;`,
  );
for (const [name, value] of Object.entries(tokens.font.size))
  lines.push(`  --da-size-${name}: ${value}px;`);
for (const value of tokens.spacing)
  lines.push(`  --da-space-${value}: ${value}px;`);
for (const name of ["radius", "control", "navigation", "motion"]) {
  for (const [key, value] of Object.entries(tokens[name])) {
    lines.push(
      `  --da-${name}-${key}: ${value}${name === "motion" ? "ms" : "px"};`,
    );
  }
}
await writeFile(
  new URL("../src/tokens.generated.css", import.meta.url),
  `/* Generated from design/tokens.json; do not edit. */\n:root {\n${lines.join("\n")}\n}\n`,
);

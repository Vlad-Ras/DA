import { copyFile, mkdir } from "node:fs/promises";
const root = new URL("../", import.meta.url);
await mkdir(new URL("dist/assets/licenses/", root), { recursive: true });
for (const [source, target] of [
  ["@fontsource/nunito/LICENSE", "nunito.txt"],
  ["@fontsource/exo-2/LICENSE", "exo-2.txt"],
  ["lucide-react/LICENSE", "lucide.txt"],
  ["lossless-json/LICENSE.md", "lossless-json.txt"],
  ["react/LICENSE", "react.txt"],
  ["react-dom/LICENSE", "react-dom.txt"],
]) {
  await copyFile(
    new URL("node_modules/" + source, root),
    new URL("dist/assets/licenses/" + target, root),
  );
}

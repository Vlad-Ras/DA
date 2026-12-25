import { describe, expect, it } from "vitest";
import tokens from "../../../../design/tokens.json";

function contrast(first: string, second: string) {
  const linear = (value: number) => {
    const s = value / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  const luminosity = (color: string) => {
    const rgb = color
      .slice(1)
      .match(/.{2}/g)!
      .map((c) => linear(parseInt(c, 16)));
    return 0.2126 * rgb[0]! + 0.7152 * rgb[1]! + 0.0722 * rgb[2]!;
  };
  const a = luminosity(first),
    b = luminosity(second);
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}
describe("Брендбук и доступность", () => {
  it("основной и вторичный текст, кнопки и семантические пары имеют контраст >= 4.5:1", () => {
    const c = tokens.color;
    for (const [text, background] of [
      [c.text, c.panel],
      [c.muted, c.canvas],
      [c.panel, c.primary],
      [c.panel, c.primaryHover],
      [c.panel, c.error],
      [c.neutral, c.neutralSoft],
      [c.info, c.infoSoft],
      [c.warning, c.warningSoft],
      [c.success, c.successSoft],
      [c.error, c.errorSoft],
    ])
      expect(contrast(text!, background!)).toBeGreaterThanOrEqual(4.5);
  });
  it("граница полей различима и соблюдены размеры целей", () => {
    expect(
      contrast(tokens.color.inputBorder, tokens.color.panel),
    ).toBeGreaterThanOrEqual(3);
    expect(tokens.control.desktop).toBe(40);
    expect(tokens.control.touch).toBeGreaterThanOrEqual(44);
  });
});

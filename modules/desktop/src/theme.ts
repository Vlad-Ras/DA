import tokens from '../design/tokens.json';

export function applyDesignTokens(): void {
  const root = document.documentElement.style;
  root.setProperty('--primary', tokens.color.primary);
  root.setProperty('--primary-hover', tokens.color.primaryHover);
  root.setProperty('--primary-soft', tokens.color.primarySoft);
  root.setProperty('--pink', tokens.color.pink);
  root.setProperty('--cyan', tokens.color.cyan);
  root.setProperty('--yellow', tokens.color.yellow);
  root.setProperty('--canvas', tokens.color.canvas);
  root.setProperty('--panel', tokens.color.panel);
  root.setProperty('--text', tokens.color.text);
  root.setProperty('--muted', tokens.color.muted);
  root.setProperty('--border', tokens.color.border);
  root.setProperty('--input-border', tokens.color.inputBorder);
  root.setProperty('--neutral', tokens.color.neutral);
  root.setProperty('--neutral-soft', tokens.color.neutralSoft);
  root.setProperty('--info', tokens.color.info);
  root.setProperty('--info-soft', tokens.color.infoSoft);
  root.setProperty('--warning', tokens.color.warning);
  root.setProperty('--warning-soft', tokens.color.warningSoft);
  root.setProperty('--success', tokens.color.success);
  root.setProperty('--success-soft', tokens.color.successSoft);
  root.setProperty('--error', tokens.color.error);
  root.setProperty('--error-soft', tokens.color.errorSoft);
  root.setProperty('--radius-small', `${tokens.radius.small}px`);
  root.setProperty('--radius-control', `${tokens.radius.control}px`);
  root.setProperty('--radius-card', `${tokens.radius.card}px`);
  root.setProperty('--control-height', `${tokens.control.desktop}px`);
  root.setProperty('--nav-wide', `${tokens.navigation.wide}px`);
  root.setProperty('--nav-collapsed', `${tokens.navigation.collapsed}px`);
  root.setProperty('--motion-fast', `${tokens.motion.fast}ms`);
  root.setProperty('--motion-standard', `${tokens.motion.standard}ms`);
}

/** The studio's colour theme. `data-theme` on <html> is the one source of truth; styles.css keys off it. */
export type Theme = "dark" | "light";

const KEY = "iakare.theme";

/** The stored theme, or dark when nothing valid is stored or storage is unavailable (tests run in Node). */
export function readTheme(): Theme {
  try {
    return globalThis.localStorage?.getItem(KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    // Storage can be blocked (private mode); the theme still applies for this page.
  }
}

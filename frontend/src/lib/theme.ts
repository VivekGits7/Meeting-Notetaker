export type Theme = 'light' | 'dark';

const STORAGE_KEY = 'meeting-console.theme';

export function currentTheme(): Theme {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

export function applyTheme(theme: Theme) {
  const root = document.documentElement;
  // Colors fade only during a manual switch, so pages never animate in on first paint.
  root.classList.add('theme-switching');
  root.dataset.theme = theme;
  window.setTimeout(() => root.classList.remove('theme-switching'), 320);
  try {
    window.localStorage.setItem(STORAGE_KEY, theme);
  } catch {
    // Private windows can block storage, the choice then lasts until the tab closes.
  }
}

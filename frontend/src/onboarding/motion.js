// Moving about a long page: smoothly, unless the reader prefers no motion.
export const calm = () => typeof matchMedia !== "undefined" && matchMedia("(prefers-reduced-motion: reduce)").matches;

// A header that stays on top of the page gives its height as --ob-head.
export const headOver = (part) => parseFloat(getComputedStyle(part).getPropertyValue("--ob-head")) || 0;

// Bring a part to `down` pixels below the top of what scrolls: `root.current` in HR's previews,
// anywhere else the page itself. The keyboard carries on from there.
export function slideTo(part, root, down = headOver(part)) {
  const view = root?.current || document.scrollingElement,
    top = root?.current ? view.getBoundingClientRect().top : 0;
  view.scrollTo({ top: view.scrollTop + part.getBoundingClientRect().top - top - down, behavior: calm() ? "auto" : "smooth" });
  part.focus({ preventScroll: true });
}

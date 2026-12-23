/**
 * Shared Framer Motion variants.
 *
 * Restraint-first: subtle fades, 8px slides, 150-240ms durations,
 * no bouncy easing, no parallax. Everything here is disabled under
 * prefers-reduced-motion (handled by the consumer with the
 * `useReducedMotion` hook or the MotionConfig provider's
 * `reducedMotion="user"`).
 */
import type { Transition, Variants } from "framer-motion";

const easeOut: Transition["ease"] = [0.22, 1, 0.36, 1]; // quick-out

/** Fade + 8px rise for section/content mounts. */
export const fadeUp: Variants = {
  hidden: { opacity: 0, y: 8 },
  visible: {
    opacity: 1,
    y: 0,
    transition: { duration: 0.24, ease: easeOut, staggerChildren: 0.04 },
  },
};

/** Scroll-triggered reveal. Pairs with `whileInView` + `viewport={{ once: true }}`. */
export const scrollReveal: Variants = {
  hidden: { opacity: 0, y: 8 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.24, ease: easeOut } },
};

/** Stagger container for lists. */
export const stagger: Variants = {
  hidden: {},
  visible: { transition: { staggerChildren: 0.04, delayChildren: 0.05 } },
};

/** Item inside a stagger container. */
export const staggerItem: Variants = {
  hidden: { opacity: 0, y: 8 },
  visible: { opacity: 1, y: 0, transition: { duration: 0.2, ease: easeOut } },
};

/** Crossfade (thumbnail <-> video preview on hover). */
export const crossfade: Variants = {
  base: { opacity: 1 },
  swap: { opacity: 0, transition: { duration: 0.15 } },
};

/** 150ms micro-interaction for buttons (press). */
export const press = { scale: 0.98, transition: { duration: 0.15, ease: easeOut } };
